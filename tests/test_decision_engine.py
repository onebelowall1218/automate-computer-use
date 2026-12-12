import json
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.decision_engine import decide
from app.decision_space import build_action_choices
from app.observation import build_snapshot, snapshot_controls
from app.run_journal import Run
from app.windows import make_window_id
from tests.helpers import FakeDecider, FakeElement, make_window, png_bytes


class DecideTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.run = Run("Make it bold", root=self.directory.name)
        self.window = make_window()
        self.window_choice = f"window_{self.window['window_id']}"
        self.snapshot = build_snapshot([FakeElement("Bold (Ctrl+B)", toggle=0)])
        self.action_id = build_action_choices(snapshot_controls(self.snapshot), self.window["window_id"], self.window["title"])[0]["id"]

    def decide(self, *choices, windows=None, snapshot=None, pinned=None, max_choices=255):
        model = FakeDecider(*choices, max_choices=max_choices)
        with patch("app.decision_engine.capture_png", return_value=png_bytes()), \
             patch("app.decision_engine.get_open_windows", return_value=[self.window] if windows is None else windows), \
             patch("app.decision_engine.observe", return_value=snapshot or self.snapshot):
            return decide("Make it bold", [], self.run, model, pinned), model

    def test_window_ids_are_opaque(self):
        self.assertNotEqual(make_window_id(1, 7), make_window_id(2, 7))
        self.assertNotIn("101", self.window["window_id"])

    def test_each_model_call_is_its_own_step(self):
        decision, model = self.decide(self.window_choice, self.action_id)
        self.assertEqual(decision.choice_id, self.action_id)
        self.assertEqual(decision.window["handle"], 101)
        self.assertEqual([(s.number, s.kind) for s in self.run.steps], [(1, "window_selection"), (2, "action_selection")])
        self.assertNotIn("handle", json.dumps(model.calls))

    def test_ambiguous_window_skips_action_selection(self):
        decision, model = self.decide("system_human")
        self.assertEqual((decision.status, len(model.calls), len(decision.windows)), ("awaiting_human", 1, 1))

    def test_no_windows_does_not_call_model(self):
        decision, model = self.decide(windows=[])
        self.assertEqual((decision.status, model.calls, self.run.steps), ("awaiting_human", [], []))

    def test_pinned_window_skips_window_selection(self):
        decision, _ = self.decide(self.action_id, pinned=self.window["window_id"])
        self.assertEqual(decision.choice_id, self.action_id)
        self.assertEqual([s.kind for s in self.run.steps], ["action_selection"])

    def test_missing_app_is_opened_by_name_and_never_asks_the_human(self):
        shell = make_window(hwnd=9, title="Taskbar")
        shell["class_name"] = "Shell_TrayWnd"
        decision, model = self.decide("open_app", "text_0", windows=[self.window, shell])
        self.assertEqual((decision.status, decision.choice_id, decision.window), ("decided", "open_app", None))
        self.assertEqual(decision.text, "Calculator")
        self.assertEqual([s.kind for s in self.run.steps], ["window_selection", "app_name_selection"])
        offered = model.calls[0]["choices"]
        self.assertIn("open_app", offered)
        self.assertFalse(any("Taskbar" in label for label in offered.values()))
        self.assertIn('Open "Calculator"', model.calls[1]["choices"].values())

    def test_typing_asks_a_second_decision_for_the_text(self):
        snapshot = build_snapshot([FakeElement("Search box", control_type="Edit", value="")])
        type_id = next(c["id"] for c in build_action_choices(snapshot_controls(snapshot), self.window["window_id"], self.window["title"])
                       if c["action"] == "type")
        model = FakeDecider(self.window_choice, type_id, "text_1")
        with patch("app.decision_engine.capture_png", return_value=png_bytes()), \
             patch("app.decision_engine.get_open_windows", return_value=[self.window]), \
             patch("app.decision_engine.observe", return_value=snapshot):
            decision = decide("Type hello into the search box", [], self.run, model)
        self.assertEqual((decision.choice_id, decision.text), (type_id, "hello"))
        self.assertEqual(self.run.steps[-1].kind, "text_selection")

    def test_controls_with_the_same_name_get_numbered_labels_and_an_occurrence(self):
        controls = snapshot_controls(build_snapshot([
            FakeElement("Brave Browser", invoke=True, rect=(0, 200, 10, 210)),
            FakeElement("Brave Browser", invoke=True, rect=(0, 100, 10, 110)),
            FakeElement("Search", invoke=True),
        ]))
        by_control = {c["control_id"]: c for c in build_action_choices(controls, "w", "Store")}
        self.assertEqual((by_control[0]["label"], by_control[0]["occurrence"]), ("Invoke control: Brave Browser [2 of 2]", 2))
        self.assertEqual((by_control[1]["label"], by_control[1]["occurrence"]), ("Invoke control: Brave Browser [1 of 2]", 1))
        self.assertEqual((by_control[2]["label"], by_control[2]["occurrence"]), ("Invoke control: Search", None))

    def test_console_window_is_hidden_from_discovery(self):
        from app.console import CONSOLE_TITLE
        from app import windows
        fake = lambda title: SimpleNamespace(
            is_visible=lambda: True, window_text=lambda: title, handle=1,
            element_info=SimpleNamespace(process_id=1, class_name="X"),
            rectangle=lambda: SimpleNamespace(left=0, top=0, right=1, bottom=1))
        desktop = SimpleNamespace(windows=lambda: [fake("Notepad"), fake(CONSOLE_TITLE)])
        with patch.object(windows, "Desktop", return_value=desktop):
            titles = [w["title"] for w in windows.get_open_windows()]
        self.assertEqual(titles, ["Notepad"])

    def test_actions_within_the_model_limit_are_not_routed(self):
        snapshot = build_snapshot([FakeElement(f"Control {i}", invoke=True) for i in range(100)])
        self.decide(self.window_choice, "system_complete", snapshot=snapshot)
        self.assertEqual([s.kind for s in self.run.steps], ["window_selection", "action_selection"])

    def test_large_action_set_is_routed_below_model_choice_limit(self):
        snapshot = build_snapshot([FakeElement(f"Control {i}", invoke=True) for i in range(100)])
        decision, model = self.decide(self.window_choice, "action_group_0", "system_complete", snapshot=snapshot, max_choices=26)
        self.assertEqual([s.kind for s in self.run.steps], ["window_selection", "action_routing", "action_selection"])
        self.assertTrue(all(len(call["choices"]) <= 26 for call in model.calls))
        self.assertEqual(decision.choice_id, "system_complete")


if __name__ == "__main__":
    unittest.main()
