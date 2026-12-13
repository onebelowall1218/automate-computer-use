import json
import os
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import config, runs
from app.actuators import PointerActuator
from app.perception.elements import Element, Scene
from app.perception.perception import Perception
from app.run_journal import Run


class HighlightConfigTests(unittest.TestCase):
    def test_off_by_default_400_ms_in_demo_mode_and_overridable(self):
        with patch.object(config, "load_env"):
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(config.highlight_ms(), 0)
            with patch.dict(os.environ, {"DEMO_MODE": "1"}, clear=True):
                self.assertEqual(config.highlight_ms(), 400)
            with patch.dict(os.environ, {"DEMO_MODE": "1", "HIGHLIGHT_MS": "0"}, clear=True):
                self.assertEqual(config.highlight_ms(), 0)

    def test_a_click_is_highlighted_before_it_happens_only_when_on(self):
        calls = []
        overlay = type("O", (), {"move_to": lambda s, *a: calls.append("move"), "pulse": lambda s: calls.append("pulse"),
                                 "highlight": lambda s, box, ms: calls.append(("highlight", box, ms)), "hide": lambda s: None})()
        actuator = PointerActuator(overlay=overlay)
        with patch("app.actuators.pointer") as pointer, patch("app.actuators.highlight_ms", return_value=400):
            actuator.click_at(100, 100, 1, "ok")
        self.assertEqual(calls[1], ("highlight", (72, 72, 128, 128), 400))
        self.assertTrue(pointer.click.called)
        calls.clear()
        with patch("app.actuators.pointer"), patch("app.actuators.highlight_ms", return_value=0):
            actuator.click_at(100, 100, 1, "ok")
        self.assertFalse(any(isinstance(call, tuple) for call in calls))


class FoundBoxTests(unittest.TestCase):
    def test_a_vision_box_is_cut_to_the_scanned_window_area(self):
        perception, scene = Perception(), Scene([], (1920, 1080), (0, 0), b"", {})
        perception._last = (scene, (300, 200, 1600, 970))
        found = perception._inside_area(scene, Element("vlm", "canvas", (250, 330, 1350, 1080), 1.0, "vlm"))
        self.assertEqual(found.bbox, (300, 330, 1350, 970))


class TraceTests(unittest.TestCase):
    def test_a_finished_run_writes_trace_json_that_the_cli_can_show_and_clean(self):
        with TemporaryDirectory() as root:
            run = Run("demo", root=root)
            with run.step("execute") as step:
                step.label = "Click Play"
            run.finish("completed", "Done.")
            trace = json.loads((Path(root) / run.run_id / "trace.json").read_text(encoding="utf-8"))
            self.assertEqual((trace["status"], trace["steps"][0]["label"]), ("completed", "Click Play"))
            self.assertIn("Click Play", runs.show(runs.find_trace(run.run_id[:6], Path(root))))
            self.assertEqual(runs.clean(0, Path(root)), 1)


if __name__ == "__main__":
    unittest.main()
