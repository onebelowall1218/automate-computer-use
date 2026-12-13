from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app import agent, decision_loop, gates
from app.decision_engine import Decision
from app.models.llm.base import LlmResult
from tests.helpers import FakeDecider, make_window

WINDOW = make_window()
COMPLETE = {"id": "system_complete", "action": "complete", "label": "Task completed"}


class FakeLlm:
    def __init__(self, *values, error=None):
        self.values, self.error, self.calls = list(values), error, []

    def ask_json(self, schema, system, user, images=()):
        self.calls.append(user)
        if self.error:
            raise self.error
        return LlmResult(schema(**self.values.pop(0)), 0.1, 100, 20, model="groq:fake")


class SessionCase(unittest.TestCase):
    def session(self, *choices):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patcher = patch("app.run_journal.LOG_ROOT", new=Path(directory.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        for target, value in [("app.gates._screen", "img"), ("app.gates._titles", ["Calculator"]), ("app.gates._screen_text", "Installed")]:
            patched = patch(target, return_value=value)
            patched.start()
            self.addCleanup(patched.stop)
        session = agent.AgentSession("Is Brave installed?", decision_model=FakeDecider(*choices))
        session.gates = True
        return session

    def with_llm(self, llm):
        patched = patch.object(gates, "planner_llm", return_value=llm)
        patched.start()
        self.addCleanup(patched.stop)
        return llm


class GateTests(SessionCase):
    def test_start_gate_without_outline_asks_no_llm(self):
        session, llm = self.session("no_outline"), self.with_llm(FakeLlm())
        gates.start_gate(session)
        self.assertEqual((session.outline, llm.calls), ([], []))

    def test_start_gate_outline_comes_from_an_llm_and_reaches_later_decisions(self):
        session = self.session("llm_outline")
        self.with_llm(FakeLlm({"steps": ["open the store", "search brave"]}))
        gates.start_gate(session)
        self.assertEqual(session.outline, ["open the store", "search brave"])
        self.assertEqual([s.kind for s in session.run.steps], ["start_gate", "outline"])
        self.assertEqual(session.run.metrics()["llm_calls"], 1)
        self.assertEqual(decision_loop._extras(session).state()["outline"], session.outline)

    def test_an_unavailable_llm_never_fails_the_run(self):
        session = self.session("llm_outline")
        self.with_llm(FakeLlm(error=RuntimeError("no key")))
        gates.start_gate(session)
        self.assertEqual(session.outline, [])

    def test_llm_help_gives_advice_for_two_decisions_and_stops_when_the_llm_fails(self):
        session = self.session()
        self.with_llm(FakeLlm({"advice": "Read the Installed label on the Brave card."}))
        gates.llm_help(session, WINDOW)
        self.assertEqual((session.llm_helps, session.advice_left), (1, gates.ADVICE_DECISIONS))
        self.assertIn("Brave card", decision_loop._extras(session).state()["llm_advice"])

        self.with_llm(FakeLlm(error=RuntimeError("down")))
        gates.llm_help(session, WINDOW)
        self.assertFalse(decision_loop._extras(session).allow_llm_help)

    def test_llm_help_is_offered_until_the_limit_and_never_twice_in_a_row(self):
        session = self.session()
        self.assertTrue(decision_loop._extras(session).allow_llm_help)
        session.last_was_help = True
        self.assertFalse(decision_loop._extras(session).allow_llm_help)
        session.last_was_help, session.llm_helps = False, gates.MIN_LLM_HELPS
        self.assertFalse(decision_loop._extras(session).allow_llm_help)

    def test_end_gate_reports_nothing_a_yes_no_or_a_written_answer(self):
        session = self.session("answer_none")
        self.assertEqual(gates.end_gate(session), "Done.")

        session = self.session("answer_yes_no", "answer_no")
        self.assertEqual(gates.end_gate(session), "No")
        self.assertEqual(session.run.metrics()["llm_calls"], 0)

        session = self.session("answer_llm")
        self.with_llm(FakeLlm({"text": "Brave is not installed; Firefox is."}))
        self.assertEqual(gates.end_gate(session), "Brave is not installed; Firefox is.")
        self.assertEqual(session.run.metrics()["llm_calls"], 1)


class FailurePathTests(SessionCase):
    def test_llm_text_never_carries_an_option_id(self):
        session = self.session()
        self.with_llm(FakeLlm({"advice": "Pick m17 or system_complete, then click win_ab12_control_3 on the board."}))
        gates.llm_help(session, WINDOW)
        self.assertEqual(session.advice, "Pick or , then click on the board.")

    def test_a_needed_answer_that_could_not_be_written_is_an_error_not_done(self):
        session = self.session("answer_llm")
        self.with_llm(FakeLlm(error=RuntimeError("down")))
        with self.assertRaises(gates.AnswerUnavailable):
            gates.end_gate(session)

    def test_completion_says_so_when_the_last_action_had_no_confirmed_effect(self):
        from app.run_journal import Run
        with TemporaryDirectory() as root:
            run = Run("x", root=root)
            with run.step("execute") as step:
                step.status = "uncertain"
            self.assertIn("no confirmed effect", decision_loop._with_unconfirmed(run, None))
            run.steps[-1].status = "ok"
            self.assertEqual(decision_loop._with_unconfirmed(run, "Done."), "Done.")


class LoopTests(SessionCase):
    def run_loop(self, *decisions):
        session = self.session()
        session.gates = False  # the gates have their own tests
        queue = list(decisions)

        def decide(instruction, history, run, model, pinned=None, text_llm=None, extras=None):
            with run.step("action_selection"):
                return queue.pop(0)

        with patch.object(decision_loop, "decide", decide):
            return decision_loop.run_decision(session, 30), session

    def complete(self, confidence):
        return Decision(choice_id="system_complete", confidence=confidence, window=WINDOW, choices=[COMPLETE])

    def test_low_confidence_completion_is_rechecked_once_then_asks_the_human(self):
        result, session = self.run_loop(self.complete(0.4), self.complete(0.4))
        self.assertEqual(result["status"], "awaiting_human")

        result, session = self.run_loop(self.complete(0.4), self.complete(0.9))
        self.assertEqual(result["status"], "completed")

    def test_a_choice_that_failed_twice_is_left_out_and_a_success_resets_it(self):
        session = self.session()
        session.failures["click_a"] = decision_loop.MAX_CHOICE_FAILURES
        session.failures["click_b"] = 1
        self.assertEqual(decision_loop._extras(session).avoid, {"click_a"})


if __name__ == "__main__":
    unittest.main()
