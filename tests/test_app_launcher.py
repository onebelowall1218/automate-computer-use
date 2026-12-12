import unittest
from unittest.mock import patch

from app import app_launcher
from app.primitives import Outcome
from tests.helpers import make_window

TASKBAR = {**make_window(hwnd=9, title="Taskbar"), "class_name": "Shell_TrayWnd"}
PAINT = make_window(hwnd=20, title="Untitled - Paint")


class OpenAppTests(unittest.TestCase):
    def open(self, windows_after, click=Outcome("ok", "clicked"), name="Paint", approved=False):
        shown = iter([[make_window()], windows_after, windows_after])
        with patch.object(app_launcher, "get_open_windows", side_effect=lambda: next(shown, windows_after)), \
             patch.object(app_launcher, "find_shell_window", return_value=TASKBAR), \
             patch.object(app_launcher, "run_primitive", return_value=click) as clicked, \
             patch.object(app_launcher, "pointer") as pointer, \
             patch.object(app_launcher, "time"), patch.object(app_launcher, "wait_for", side_effect=lambda check, seconds: check()):
            return app_launcher.open_app(name, approved=approved), clicked, pointer

    def test_clicks_start_types_the_name_and_presses_enter(self):
        outcome, clicked, pointer = self.open([make_window(), PAINT])
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.value["title"], "Untitled - Paint")
        self.assertEqual(clicked.call_args.args[:2], ("click", 9))
        pointer.type_text.assert_called_once_with("Paint")
        pointer.press_enter.assert_called_once()
        pointer.press_windows_key.assert_not_called()

    def test_failed_start_click_falls_back_to_the_windows_key(self):
        _, _, pointer = self.open([make_window(), PAINT], click=Outcome("failed", "no pattern"))
        pointer.press_windows_key.assert_called_once()

    def test_no_new_window_closes_start_and_fails(self):
        outcome, _, pointer = self.open([make_window()])
        self.assertEqual(outcome.status, "failed")
        pointer.press_escape.assert_called_once()

    def test_risky_apps_need_approval_before_anything_is_clicked(self):
        outcome, clicked, _ = self.open([make_window(), PAINT], name="PowerShell")
        self.assertEqual(outcome.status, "blocked")
        clicked.assert_not_called()


if __name__ == "__main__":
    unittest.main()
