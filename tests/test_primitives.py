import unittest
from unittest.mock import patch

from app import primitives
from app.observation import build_snapshot
from app.selectors import Selector
from tests.helpers import FakeElement


class PrimitiveTests(unittest.TestCase):
    def setUp(self):
        for name, value in (("SETTLE_SECONDS", 0.2), ("FIND_SECONDS", 0.2)):
            patcher = patch.object(primitives, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_on(self, elements, name, selector, snapshots=None, **params):
        snapshot = build_snapshot(elements, include_static=name == "read")
        sequence = snapshots or [snapshot]
        with patch.object(primitives, "observe", side_effect=[snapshot] + sequence[1:] + sequence[-1:] * 50):
            return primitives.run_primitive(name, 1, selector, **params)

    def test_set_toggle_changes_state_and_verifies(self):
        bold = FakeElement("Bold", toggle=0)
        outcome = self.run_on([bold], "set_toggle", Selector(name="Bold"), on=True)

        self.assertEqual((outcome.status, outcome.evidence), ("ok", "toggle=on"))
        self.assertEqual(bold.calls, ["toggle"])

    def test_set_toggle_is_idempotent(self):
        bold = FakeElement("Bold", toggle=1)
        outcome = self.run_on([bold], "set_toggle", Selector(name="Bold"), on=True)

        self.assertTrue(outcome.ok)
        self.assertEqual(bold.calls, [])

    def test_missing_ambiguous_disabled_and_unsupported_targets_fail_without_acting(self):
        cases = [
            ([FakeElement("Bold", toggle=0)], Selector(name="Settings"), "not found"),
            ([FakeElement("Item", invoke=True), FakeElement("Item", invoke=True)], Selector(name="Item"), "ambiguous"),
            ([FakeElement("Go", invoke=True, enabled=False)], Selector(name="Go"), "disabled"),
            ([FakeElement("Go", toggle=0)], Selector(name="Go"), "not found"),
        ]
        for elements, selector, expected in cases:
            outcome = self.run_on(elements, "invoke", selector)
            self.assertEqual(outcome.status, "failed")
            self.assertIn(expected, outcome.evidence)
            self.assertEqual(elements[0].calls, [])

    def test_risky_control_is_blocked_until_approved(self):
        delete = FakeElement("Delete", invoke=True)
        blocked = self.run_on([delete], "invoke", Selector(name="Delete"))
        self.assertEqual(blocked.status, "blocked")
        self.assertEqual(delete.calls, [])

        self.run_on([delete], "invoke", Selector(name="Delete"), approved=True)
        self.assertEqual(delete.calls, ["invoke"])

    def test_invoke_is_ok_when_something_changed_and_uncertain_when_not(self):
        ok_button = FakeElement("Open", invoke=True)
        before = build_snapshot([ok_button])
        changed = build_snapshot([ok_button, FakeElement("Dialog", invoke=True)])

        self.assertEqual(self.run_on([ok_button], "invoke", Selector(name="Open"),
                                     snapshots=[before, changed]).status, "ok")
        self.assertEqual(self.run_on([ok_button], "invoke", Selector(name="Open"),
                                     snapshots=[before, before]).status, "uncertain")

    def test_set_value_verifies_the_text_landed(self):
        box = FakeElement("Search", control_type="Edit", value="")
        outcome = self.run_on([box], "set_value", Selector(name="Search"), text="hello")

        self.assertTrue(outcome.ok)
        self.assertEqual(box.calls, ["set_value:hello"])

    def test_set_value_fails_when_the_control_ignores_it(self):
        box = FakeElement("Search", control_type="Edit", value="")
        box.iface_value.SetValue = lambda text: None
        outcome = self.run_on([box], "set_value", Selector(name="Search"), text="hello")

        self.assertEqual(outcome.status, "failed")

    def test_read_prefers_value_then_text_then_name(self):
        by_value = FakeElement("Box", control_type="Edit", value="typed")
        by_text = FakeElement("Doc", control_type="Document", text="body text")
        by_name = FakeElement("Display is 5", control_type="Text")

        self.assertEqual(self.run_on([by_value], "read", Selector(name="Box")).value, "typed")
        self.assertEqual(self.run_on([by_text], "read", Selector(name="Doc")).value, "body text")
        self.assertEqual(self.run_on([by_name], "read", Selector(name="Display is 5")).value, "Display is 5")

    def test_select_verifies_selection(self):
        item = FakeElement("Row", control_type="ListItem", selection_item=False)
        self.assertTrue(self.run_on([item], "select", Selector(name="Row")).ok)

    def test_target_that_appears_late_is_still_found(self):
        late = FakeElement("Word wrap", toggle=0)
        empty, found = build_snapshot([]), build_snapshot([late])
        with patch.object(primitives, "observe", side_effect=[empty, empty, found] + [found] * 20):
            outcome = primitives.run_primitive("set_toggle", 1, Selector(name="Word wrap"), on=True)

        self.assertTrue(outcome.ok)

    def test_wait_for_returns_the_value_or_none(self):
        self.assertEqual(primitives.wait_for(lambda: "done", timeout=0.2), "done")
        self.assertIsNone(primitives.wait_for(lambda: None, timeout=0.2, interval=0.05))


if __name__ == "__main__":
    unittest.main()
