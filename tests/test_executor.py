import unittest
from unittest.mock import patch

from app import action_executor, primitives
from app.action_executor import (
    NeedsApprovalError, StaleExecutionError, WindowNotFoundError, execute_action,
)
from app.decision_space import build_action_choices
from app.observation import build_snapshot, snapshot_controls
from tests.helpers import FakeElement, make_window

WINDOW = make_window()


def choice_id(snapshot, action):
    choices = build_action_choices(snapshot_controls(snapshot), WINDOW["window_id"], WINDOW["title"])
    return next(c["id"] for c in choices if c["action"] == action)


class ExecutorTests(unittest.TestCase):
    def setUp(self):
        for name, value in (("SETTLE_SECONDS", 0.2), ("FIND_SECONDS", 0.2)):
            patcher = patch.object(primitives, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def execute(self, elements, action, resolved=WINDOW, expected=None, approved=False, live=None):
        snapshot = build_snapshot(elements)
        wanted = choice_id(snapshot, action)
        live_snapshot = build_snapshot(live if live is not None else elements)
        with patch.object(action_executor, "resolve_window_id", return_value=resolved), \
             patch.object(action_executor, "observe", return_value=live_snapshot), \
             patch.object(primitives, "observe", return_value=live_snapshot):
            return execute_action(WINDOW["window_id"], wanted, expected_window=expected, approved=approved)

    def test_turn_on_toggles_and_reports_verified_state(self):
        bold = FakeElement("Bold (Ctrl+B)", toggle=0)
        result = self.execute([bold], "turn_on")

        self.assertEqual((result["status"], result["evidence"]), ("ok", "toggle=on"))
        self.assertEqual(bold.calls, ["toggle"])

    def test_turning_on_something_already_on_does_nothing(self):
        bold = FakeElement("Bold (Ctrl+B)", toggle=1)
        self.execute([bold], "turn_on")
        self.assertEqual(bold.calls, [])

    def test_read_returns_the_value(self):
        box = FakeElement("Search", control_type="Edit", value="hello")
        self.assertEqual(self.execute([box], "read")["value"], "hello")

    def test_unknown_window_is_rejected(self):
        with self.assertRaises(WindowNotFoundError):
            self.execute([FakeElement("Go", invoke=True)], "invoke", resolved=None)

    def test_changed_window_identity_is_rejected(self):
        with self.assertRaises(StaleExecutionError):
            self.execute([FakeElement("Go", invoke=True)], "invoke", expected={**WINDOW, "title": "Other"})

    def test_choice_goes_stale_when_the_control_changes_underneath_it(self):
        with self.assertRaises(StaleExecutionError):
            self.execute([FakeElement("Go", invoke=True)], "invoke", live=[FakeElement("Stop", invoke=True)])

    def test_risky_control_needs_approval_then_runs(self):
        delete = FakeElement("Delete", invoke=True)
        with self.assertRaises(NeedsApprovalError):
            self.execute([delete], "invoke")
        self.assertEqual(delete.calls, [])

        self.execute([delete], "invoke", approved=True)
        self.assertEqual(delete.calls, ["invoke"])


if __name__ == "__main__":
    unittest.main()
