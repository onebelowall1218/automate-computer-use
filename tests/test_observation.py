import unittest

from app.observation import build_snapshot, diff, render
from tests.helpers import FakeElement


class SnapshotTests(unittest.TestCase):
    def test_keeps_only_visible_named_actionable_controls(self):
        elements = [
            FakeElement("Bold", toggle=0),
            FakeElement("", toggle=0),
            FakeElement("Hidden", toggle=0, visible=False),
            FakeElement("Flat", toggle=0, rect=(0, 0, 0, 0)),
            FakeElement("Label", control_type="Text"),
            FakeElement("Ok", invoke=True),
        ]
        names = [c.name for c in build_snapshot(elements).controls]
        self.assertEqual(names, ["Bold", "Ok"])

    def test_static_text_is_included_only_on_request(self):
        elements = [FakeElement("Display is 5", control_type="Text")]
        self.assertEqual(build_snapshot(elements).controls, [])
        self.assertEqual(len(build_snapshot(elements, include_static=True).controls), 1)

    def test_refs_state_and_value_are_reported(self):
        elements = [FakeElement("Bold", toggle=1), FakeElement("Search", control_type="Edit", value="hi")]
        snapshot = build_snapshot(elements)

        self.assertEqual([c.ref for c in snapshot.controls], ["c1", "c2"])
        self.assertEqual(snapshot.controls[0].state, "toggle=on")
        self.assertEqual(snapshot.controls[1].value, "hi")

    def test_cap_counts_the_elements_it_did_not_examine(self):
        elements = [FakeElement(f"B{i}", invoke=True) for i in range(10)]
        snapshot = build_snapshot(elements, max_controls=4)

        self.assertEqual(len(snapshot.controls), 4)
        self.assertEqual(snapshot.truncated, 6)

    def test_render_is_one_compact_line_per_control(self):
        snapshot = build_snapshot([FakeElement("Bold", toggle=0), FakeElement("", "okId", invoke=True, enabled=False)])
        snapshot.title = "Notepad"

        self.assertEqual(render(snapshot).splitlines(), [
            'window "Notepad"', 'c1 Button "Bold" toggle=off', "c2 Button #okId disabled",
        ])


class DiffTests(unittest.TestCase):
    def test_reports_added_removed_changed_and_title(self):
        before = build_snapshot([FakeElement("Bold", toggle=0), FakeElement("Old", invoke=True)])
        after = build_snapshot([FakeElement("Bold", toggle=1), FakeElement("New", invoke=True)])
        before.title, after.title = "A", "B"
        result = diff(before, after)

        self.assertEqual(result.added, ['Button "New"'])
        self.assertEqual(result.removed, ['Button "Old"'])
        self.assertEqual(len(result.changed), 1)
        self.assertEqual(result.title, ("A", "B"))

    def test_identical_snapshots_are_empty(self):
        snapshot = build_snapshot([FakeElement("Bold", toggle=0), FakeElement("Bold", toggle=0)])
        self.assertTrue(diff(snapshot, snapshot).empty)


if __name__ == "__main__":
    unittest.main()
