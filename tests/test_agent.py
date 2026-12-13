from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import ANY, patch

from app import agent, decision_loop
from app.decision_engine import Decision
from tests.helpers import make_window

WINDOW = make_window()
TOGGLE = {"id": "toggle_bold", "action": "turn_on", "label": "Turn on: Bold",
          "window_title": "Notepad"}
COMPLETE = {"id": "system_complete", "action": "complete", "label": "Task completed"}
WAIT = {"id": "system_wait", "action": "wait", "label": "Wait"}


def decision(choice, status="decided"):
    return Decision(
        status=status, choice_id=choice["id"], window=WINDOW,
        windows=[], choices=[choice],
    )


def fake_decide(*decisions, pins=None):
    """Return a decide() stand-in that records one model step per call."""
    queue = list(decisions)

    def decide(instruction, history, run, model, pinned=None, text_llm=None, extras=None):
        if pins is not None:
            pins.append(pinned)
        result = queue.pop(0)
        with run.step("action_selection") as step:
            step.choice_id = result.choice_id
        return result

    return decide


class AgentTests(unittest.TestCase):
    def setUp(self):
        agent.SESSIONS.clear()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patcher = patch("app.run_journal.LOG_ROOT", new=__import__("pathlib").Path(directory.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_with(self, *decisions, execute=None, answers=(), pins=None):
        """Start a run, then apply each (choice_id, text) answer; return the last result."""
        execute = execute or (lambda *args, **kwargs: {"status": "ok", "evidence": "toggle=on", "value": None})
        with patch.object(decision_loop, "decide", fake_decide(*decisions, pins=pins)), \
             patch.object(decision_loop, "execute_action", side_effect=execute) as executed, \
             patch.object(decision_loop, "WAIT_SECONDS", 0):
            result = agent.start_agent("Make it bold")
            for choice_id, text in answers:
                result = agent.resume_agent(result["run_id"], choice_id, text)
        return result, executed

    def test_model_calls_and_executions_are_numbered_steps(self):
        result, executed = self.run_with(decision(TOGGLE), decision(COMPLETE))

        self.assertEqual(result["status"], "completed")
        self.assertEqual(executed.call_count, 1)
        executed.assert_called_once_with(
            WINDOW["window_id"], "toggle_bold", expected_window=WINDOW, approved=False, text=None, actuator=ANY)
        self.assertEqual([s["step"] for s in result["history"]], [2])
        self.assertEqual(result["history"][0]["kind"], "execute")

    def test_window_is_kept_after_an_action_that_worked_but_not_after_one_that_failed(self):
        pins = []
        self.run_with(decision(TOGGLE), decision(WAIT), decision(COMPLETE), pins=pins)
        self.assertEqual(pins, [None, WINDOW["window_id"], WINDOW["window_id"]])

        def failing(*args, **kwargs):
            raise RuntimeError("control is gone")

        pins = []
        self.run_with(decision(TOGGLE), decision(COMPLETE), execute=failing, pins=pins)
        self.assertEqual(pins, [None, None])

    def test_a_system_point_that_found_nothing_counts_as_a_failure_so_it_is_dropped_after_two(self):
        missed = Decision(choice_id="system_wait", window=WINDOW, choices=[WAIT], point_missed="system_point")
        seen = []

        def decide(instruction, history, run, model, pinned=None, text_llm=None, extras=None):
            seen.append(extras.avoid)
            with run.step("action_selection"):
                return missed if len(seen) < 3 else decision(COMPLETE)

        with patch.object(decision_loop, "decide", decide), patch.object(decision_loop, "WAIT_SECONDS", 0):
            agent.start_agent("x")
        self.assertEqual(["system_point" in avoid for avoid in seen], [False, False, True])

    def test_repeating_the_action_just_run_pauses_and_continue_allows_it(self):
        result, executed = self.run_with(decision(TOGGLE), decision(TOGGLE))

        self.assertEqual(result["status"], "awaiting_human")
        self.assertEqual(executed.call_count, 1)

        result, executed = self.run_with(
            decision(TOGGLE), decision(TOGGLE), decision(TOGGLE), decision(COMPLETE),
            answers=[("continue", None)],
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(executed.call_count, 2)

    def test_a_different_action_in_between_allows_repeating(self):
        other = {**TOGGLE, "id": "other"}
        result, executed = self.run_with(decision(TOGGLE), decision(other), decision(TOGGLE), decision(COMPLETE))

        self.assertEqual(result["status"], "completed")
        self.assertEqual(executed.call_count, 3)

    def test_cancel_stops_the_loop_at_the_next_step(self):
        session = agent.AgentSession("x")
        session.cancel()
        with patch.object(decision_loop, "decide") as decide:
            outcome = decision_loop.run_decision(session, agent.MAX_STEPS)
        self.assertEqual(outcome["status"], "cancelled")
        decide.assert_not_called()

    def test_failed_execution_is_recorded_and_loop_continues(self):
        def fail(*args, **kwargs):
            raise RuntimeError("boom")

        result, _ = self.run_with(decision(TOGGLE), decision(COMPLETE), execute=fail)

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["history"][0]["status"], "failed")
        self.assertEqual(result["history"][0]["error"], "boom")

    def test_outcome_evidence_and_status_are_recorded(self):
        uncertain = lambda *a, **k: {"status": "uncertain", "evidence": "no visible change", "value": None}
        result, _ = self.run_with(decision(TOGGLE), decision(COMPLETE), execute=uncertain)

        self.assertEqual(result["history"][0]["status"], "uncertain")
        self.assertIn("no visible change", result["history"][0]["label"])

    def test_risky_action_asks_for_approval_and_runs_once_approved(self):
        calls = []

        def execute(window_id, choice_id, expected_window=None, approved=False, text=None, actuator=None):
            calls.append(approved)
            if not approved:
                raise decision_loop.NeedsApprovalError('"Delete" looks risky')
            return {"status": "ok", "evidence": "the window changed", "value": None}

        result, _ = self.run_with(
            decision(TOGGLE), decision(TOGGLE), decision(COMPLETE),
            execute=execute, answers=[("approve", None)],
        )
        self.assertEqual(calls, [False, True])
        self.assertEqual(result["status"], "completed")

        blocked, _ = self.run_with(decision(TOGGLE), execute=execute)
        self.assertEqual(blocked["status"], "awaiting_human")
        self.assertEqual([o["id"] for o in blocked["question"]["options"]], ["approve", "continue", "stop"])

    def test_wait_is_a_step(self):
        result, _ = self.run_with(decision(WAIT), decision(COMPLETE))

        self.assertEqual([s["kind"] for s in result["history"]], ["wait"])

    def test_ambiguous_window_asks_which_window_and_pins_the_answer(self):
        windows = [{"window_id": "win_a", "title": "A", "class_name": "X"},
                   {"window_id": "win_b", "title": "B", "class_name": "X"}]
        ambiguous = Decision(status="awaiting_human", message="Which window?", windows=windows)
        pins = []
        result, executed = self.run_with(
            ambiguous, decision(COMPLETE), answers=[("win_b", "the second one")], pins=pins,
        )

        self.assertEqual(pins, [None, "win_b"])
        self.assertEqual(result["status"], "completed")
        human = [s for s in result["history"] if s["kind"] == "human"]
        self.assertEqual(human[0]["label"], "B - the second one")
        executed.assert_not_called()

    def test_awaiting_human_exposes_options_and_stop(self):
        windows = [{"window_id": "win_a", "title": "A", "class_name": "X"}]
        ambiguous = Decision(status="awaiting_human", message="Which window?", windows=windows)
        result, _ = self.run_with(ambiguous)

        self.assertEqual(result["status"], "awaiting_human")
        self.assertEqual([o["id"] for o in result["question"]["options"]], ["win_a", "stop"])

    def test_stop_cancels_the_run(self):
        ambiguous = Decision(status="awaiting_human", message="Which window?")
        result, _ = self.run_with(ambiguous, answers=[("stop", None)])

        self.assertEqual(result["status"], "cancelled")

    def test_human_steps_continue_the_step_numbering(self):
        ambiguous = Decision(status="awaiting_human", message="Which window?")
        result, _ = self.run_with(ambiguous, decision(COMPLETE), answers=[(None, "use notepad")])

        self.assertEqual([s["step"] for s in result["history"]], [2])
        self.assertEqual(result["history"][0]["kind"], "human")

    def test_respond_requires_a_waiting_run(self):
        result, _ = self.run_with(decision(COMPLETE))

        with self.assertRaises(agent.NotAwaitingHumanError):
            agent.resume_agent(result["run_id"], "continue")
        with self.assertRaises(agent.UnknownRunError):
            agent.resume_agent("missing", "continue")

    def test_waiting_runs_are_listed_first(self):
        self.run_with(decision(COMPLETE))
        waiting, _ = self.run_with(Decision(status="awaiting_human", message="?"))

        self.assertEqual(agent.list_sessions()[0]["run_id"], waiting["run_id"])

    def test_loop_is_bounded_by_steps_not_iterations(self):
        waits = [decision(WAIT)] * 100
        result, _ = self.run_with(*waits)

        self.assertEqual(result["status"], "max_steps_reached")
        self.assertEqual(len(result["history"]), agent.MAX_STEPS // 2)


if __name__ == "__main__":
    unittest.main()
