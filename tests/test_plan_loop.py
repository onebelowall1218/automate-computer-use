from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from app import agent, plan_loop
from app.models import LlmResult, ModelError
from app.planner import Check, Plan, PlanStep, Target
from app.primitives import Outcome
from tests.helpers import make_window

CALC = {**make_window(hwnd=11, title="Calculator"), "handle": 11}
OTHER_CALC = {**make_window(hwnd=12, title="Calculator"), "handle": 12}


def press(name, **extra):
    return PlanStep(action="invoke", window="Calculator", target=Target(name=name), **extra)


def plan(steps=(), checks=(), status="continue", reason=""):
    return Plan(status=status, reason=reason, steps=list(steps), checks=list(checks))


def not_open_yet(title, windows=None):
    """No window is open before launching; later lookups pass the window list and match normally."""
    return [] if windows is None else [w for w in windows if title.lower() in w["title"].lower()]


SHOWS_FIVE = Check(kind="value_contains", window="Calculator", expected="5")


class FakeLlm:
    def __init__(self, *plans):
        self.plans, self.prompts = list(plans), []

    def ask_json(self, schema, system, user):
        self.prompts.append(user)
        value = self.plans.pop(0)
        if isinstance(value, Exception):
            raise value
        return LlmResult(value, 0.1)


class PlanLoopTests(unittest.TestCase):
    def setUp(self):
        agent.SESSIONS.clear()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for target, value in [("app.run_journal.LOG_ROOT", Path(directory.name)),
                              ("app.plan_loop.CHECK_SECONDS", 0)]:
            patcher = patch(target, new=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_plans(self, *plans, windows=(CALC,), primitive=None, checks=None, answers=()):
        llm = FakeLlm(*plans)
        primitive = primitive or (lambda *a, **k: Outcome("ok", "the window changed"))
        checks = checks or (lambda check, default=None: (True, "matches"))
        with patch.object(plan_loop, "get_open_windows", side_effect=lambda: list(windows)), \
             patch.object(plan_loop, "_observations", return_value={}), \
             patch.object(plan_loop, "run_primitive", side_effect=primitive) as acted, \
             patch.object(plan_loop, "evaluate", side_effect=checks):
            result = agent.start_agent("Add 2 and 3", mode="plan", llm=llm)
            for choice_id, text in answers:
                result = agent.resume_agent(result["run_id"], choice_id, text)
        return result, llm, acted

    def test_verified_plan_completes_with_numbered_steps(self):
        result, llm, acted = self.run_plans(plan([press("Two"), press("Plus")], [SHOWS_FIVE]))

        self.assertEqual(result["status"], "completed")
        self.assertIn("Verified 1", result["message"])
        self.assertEqual([h["kind"] for h in result["history"]], ["execute", "execute", "verify"])
        self.assertEqual(acted.call_count, 2)
        self.assertEqual(len(llm.prompts), 1)
        steps = agent.get_session(result["run_id"]).run.steps
        self.assertEqual([(s.number, s.kind) for s in steps], [(1, "plan"), (2, "execute"), (3, "execute"), (4, "verify")])

    def test_no_checks_gets_one_review_then_is_reported_as_unverified(self):
        result, llm, _ = self.run_plans(plan([press("Two")]), plan(status="done"))
        self.assertEqual(result["status"], "completed")
        self.assertIn("nothing was verified", result["message"])
        self.assertIn("nothing checks the result", llm.prompts[1])

    def test_stuck_review_after_successful_steps_is_unverified_not_a_question(self):
        result, _, _ = self.run_plans(plan([press("Two")]), plan(status="stuck", reason="cannot verify"))
        self.assertEqual(result["status"], "completed")
        self.assertIn("nothing was verified: cannot verify", result["message"])

    def test_review_can_add_the_missing_steps_and_a_check(self):
        result, llm, acted = self.run_plans(plan([press("Two")]), plan([press("Equals")], [SHOWS_FIVE]))
        self.assertIn("Verified 1", result["message"])
        self.assertEqual(acted.call_count, 2)

    def test_failed_step_replans_with_the_failure_as_evidence(self):
        outcomes = iter([Outcome("failed", "target not found"), Outcome("ok", "the window changed")])
        result, llm, _ = self.run_plans(
            plan([press("Two")], [SHOWS_FIVE]), plan([press("Two")], [SHOWS_FIVE]),
            primitive=lambda *a, **k: next(outcomes),
        )
        self.assertEqual(result["status"], "completed")
        self.assertIn("target not found", llm.prompts[1])

    def test_failed_check_replans_then_asks_after_the_limit(self):
        never = lambda check, default=None: (False, "display is 0")
        plans = [plan([press("Two")], [SHOWS_FIVE]) for _ in range(plan_loop.MAX_REPLANS + 1)]
        result, llm, _ = self.run_plans(*plans, checks=never)

        self.assertEqual(result["status"], "awaiting_human")
        self.assertIn("did not work after several tries", result["message"])
        self.assertIn("display is 0", llm.prompts[1])

    def test_launch_opens_the_app_by_name_then_replans_and_risky_apps_need_approval(self):
        opened = []
        def open_by_name(name, actuator=None, approved=False):
            opened.append(name)
            return Outcome("ok", "appeared", value=CALC)
        steps = [PlanStep(action="launch", app="Calculator"), press("Two")]
        with patch.object(plan_loop, "open_app", side_effect=open_by_name), \
             patch.object(plan_loop, "match_windows", side_effect=not_open_yet):
            result, llm, _ = self.run_plans(plan(steps, [SHOWS_FIVE]), plan([press("Two")], [SHOWS_FIVE]))
        self.assertEqual(opened, ["Calculator"])
        self.assertEqual(len(llm.prompts), 2)

        blocked = Outcome("blocked", "can change the system")
        with patch.object(plan_loop, "open_app", return_value=blocked):
            risky, _, _ = self.run_plans(plan([PlanStep(action="launch", app="PowerShell")], [SHOWS_FIVE]))
        self.assertEqual(risky["status"], "awaiting_human")
        self.assertIn("Approve", [option["label"] for option in risky["question"]["options"]][0])

    def test_ambiguous_window_asks_and_resumes_with_the_answer(self):
        result, _, acted = self.run_plans(
            plan([press("Two")], [SHOWS_FIVE]), windows=(CALC, OTHER_CALC),
        )
        self.assertEqual(result["status"], "awaiting_human")
        self.assertEqual(len(result["question"]["options"]), 3)
        self.assertEqual(acted.call_count, 0)

        chosen = result["question"]["options"][1]["id"]
        with patch.object(plan_loop, "get_open_windows", return_value=[CALC, OTHER_CALC]), \
             patch.object(plan_loop, "run_primitive", return_value=Outcome("ok", "done")) as acted, \
             patch.object(plan_loop, "evaluate", return_value=(True, "ok")):
            done = agent.resume_agent(result["run_id"], chosen)
        self.assertEqual(done["status"], "completed")
        self.assertEqual(acted.call_args.args[1], OTHER_CALC["handle"] if chosen == OTHER_CALC["window_id"] else CALC["handle"])

    def test_blocked_step_asks_for_approval_then_runs_the_same_step(self):
        calls = []

        def primitive(name, hwnd, selector, approved=False, **params):
            calls.append(approved)
            return Outcome("ok", "done") if approved else Outcome("blocked", '"Close" looks risky')

        result, llm, _ = self.run_plans(plan([press("Close")], [SHOWS_FIVE]), primitive=primitive, answers=[("approve", None)])

        self.assertEqual(calls, [False, True])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(llm.prompts), 1)

    def test_stuck_after_trying_asks_and_a_first_stuck_is_retried_once(self):
        result, llm, _ = self.run_plans(plan(status="stuck", reason="no"), plan([press("Two")], [SHOWS_FIVE]))
        self.assertEqual(result["status"], "completed")
        self.assertIn("said stuck before trying", llm.prompts[1])

        stuck, _, _ = self.run_plans(plan(status="stuck", reason="a"), plan(status="stuck", reason="no way"))
        self.assertEqual(stuck["status"], "awaiting_human")
        self.assertEqual(stuck["message"], "no way")

    def test_state_check_without_a_target_uses_the_last_steps_target(self):
        check = Check(kind="state_is", expected="toggle=on")
        seen = []
        self.run_plans(plan([press("Subscribe")], [check]),
                       checks=lambda c, default=None: seen.append(c.target) or (True, "ok"))
        self.assertEqual(seen[0].name, "Subscribe")

    def test_planner_failure_ends_the_run_with_an_error(self):
        result, _, _ = self.run_plans(ModelError("model returned invalid JSON twice"))
        self.assertEqual(result["status"], "error")
        self.assertIn("planner failed", result["message"])


class WindowChoiceTests(unittest.TestCase):
    def test_a_title_named_in_the_instruction_beats_a_page_that_mentions_it(self):
        page = {**make_window(hwnd=1, title="Free online calculator - Google Search - Google Chrome"), "handle": 1}
        other = {**make_window(hwnd=2, title="Inbox - Mail"), "handle": 2}
        picked = plan_loop._best_matches("Click the Close Calculator button in the calculator", [page, other, CALC])
        self.assertEqual(picked[0]["handle"], CALC["handle"])

    def test_no_overlap_means_no_guess(self):
        self.assertEqual(plan_loop._best_matches("Do something", [CALC]), [])


class PlanSchemaTests(unittest.TestCase):
    def test_continue_needs_steps(self):
        with self.assertRaises(ValidationError):
            Plan(status="continue")

    def test_checkbox_must_use_set_toggle(self):
        with self.assertRaises(ValidationError):
            PlanStep(action="invoke", target=Target(name="Subscribe", control_type="CheckBox"))

    def test_state_check_values_are_limited(self):
        with self.assertRaises(ValidationError):
            Check(kind="state_is", expected="file:///x")


if __name__ == "__main__":
    unittest.main()
