from types import SimpleNamespace
import unittest

from app.observation import build_snapshot
from app.policy import needs_human
from app.selectors import Selector, resolve
from tests.helpers import FakeElement


def snapshot_of(*elements):
    return build_snapshot(list(elements))


class SelectorTests(unittest.TestCase):
    def test_automation_id_and_type_narrow_the_match(self):
        snapshot = snapshot_of(FakeElement("Add", "plusButton", invoke=True),
                               FakeElement("Add", "other", invoke=True))
        match = resolve(snapshot, Selector(automation_id="plusButton"))
        self.assertEqual(match.control.automation_id, "plusButton")
        self.assertFalse(match.ambiguous)

    def test_exact_name_beats_substring_and_fuzzy(self):
        snapshot = snapshot_of(FakeElement("Bold (Ctrl+B)", toggle=0), FakeElement("Bold", toggle=0))
        self.assertEqual(resolve(snapshot, Selector(name="Bold")).control.name, "Bold")

    def test_fuzzy_name_matches_small_differences(self):
        snapshot = snapshot_of(FakeElement("Word wrap", toggle=0))
        self.assertIsNotNone(resolve(snapshot, Selector(name="Word-wrap")).control)

    def test_unrelated_name_is_not_found(self):
        snapshot = snapshot_of(FakeElement("Bold", toggle=0))
        self.assertIsNone(resolve(snapshot, Selector(name="Settings")).control)

    def test_two_equally_good_matches_are_ambiguous(self):
        snapshot = snapshot_of(FakeElement("Item", invoke=True), FakeElement("Item", invoke=True))
        self.assertTrue(resolve(snapshot, Selector(name="Item")).ambiguous)

    def test_pattern_filter_ignores_a_label_nested_in_a_button(self):
        snapshot = snapshot_of(FakeElement("Save as", control_type="MenuItem", invoke=True),
                               FakeElement("Save as", control_type="Text", text="x"))
        match = resolve(snapshot, Selector(name="Save as"), pattern="invoke")
        self.assertFalse(match.ambiguous)
        self.assertEqual(match.control.control_type, "MenuItem")

    def test_ordinal_picks_by_screen_position_not_tree_order(self):
        snapshot = snapshot_of(
            FakeElement("Third", control_type="Hyperlink", invoke=True, rect=(0, 300, 10, 310)),
            FakeElement("First", control_type="Hyperlink", invoke=True, rect=(0, 100, 10, 110)),
            FakeElement("Second", control_type="Hyperlink", invoke=True, rect=(0, 200, 10, 210)),
        )
        match = resolve(snapshot, Selector(control_type="Hyperlink", ordinal=2))
        self.assertEqual(match.control.name, "Second")
        self.assertIsNone(resolve(snapshot, Selector(control_type="Hyperlink", ordinal=4)).control)


class PolicyTests(unittest.TestCase):
    def control(self, name="", automation_id=""):
        return snapshot_of(FakeElement(name, automation_id, invoke=True)).controls[0]

    def test_ordinal_counts_only_the_best_name_matches(self):
        snapshot = build_snapshot([FakeElement("Brave Browser App", invoke=True, rect=(0, 300, 10, 310)),
                                   FakeElement("Brave Browser App", invoke=True, rect=(0, 100, 10, 110)),
                                   FakeElement("Brave Browser", invoke=True, rect=(0, 0, 10, 10))])
        match = resolve(snapshot, Selector(name="Brave Browser App", ordinal=2), "invoke")
        self.assertEqual(match.control.rectangle[1], 300)

    def test_install_and_download_need_a_human(self):
        for name in ("Install", "Download now"):
            self.assertIsNotNone(needs_human("invoke", SimpleNamespace(name=name, automation_id="")))

    def test_risky_names_need_a_human(self):
        for name in ("Delete", "Close tab", "Sign out", "Pay now"):
            self.assertIsNotNone(needs_human("invoke", self.control(name)), name)

    def test_risky_words_in_automation_ids_are_caught(self):
        self.assertIsNotNone(needs_human("invoke", self.control("", "CloseButton")))

    def test_ordinary_and_read_only_actions_pass(self):
        self.assertIsNone(needs_human("invoke", self.control("Bold")))
        self.assertIsNone(needs_human("invoke", self.control("Disclosure")))
        self.assertIsNone(needs_human("read", self.control("Delete")))


if __name__ == "__main__":
    unittest.main()
