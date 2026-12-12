from dataclasses import dataclass, field
from pathlib import Path
import shutil
import tempfile

import win32con
import win32gui

from app.observation import observe
from app.primitives import launch, run_primitive, wait_for
from app.selectors import Selector, resolve
from app.windows import get_open_windows

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
LINKS_PAGE = Path(__file__).parent / "fixtures" / "links.html"


class TaskFailed(Exception):
    pass


def close_notepad_tab(hwnd, file_name):
    """Close one of our own tabs, so eval files do not pile up in the user's Notepad session."""
    if not run_primitive("select", hwnd, Selector(name=f"{file_name}.", control_type="TabItem")).ok:
        return
    run_primitive("invoke", hwnd, Selector(name="Close Tab"), approved=True)
    run_primitive("invoke", hwnd, Selector(name="Don't save"), approved=True)


@dataclass
class StepRecord:
    primitive: str
    status: str
    evidence: str
    observe_ms: float


@dataclass
class Env:
    """What a task script uses: launch apps, run primitives, and clean up after itself."""

    directory: Path = field(default_factory=lambda: Path(tempfile.mkdtemp(prefix="eval_")))
    steps: list = field(default_factory=list)
    _windows: list = field(default_factory=list)
    _notepad_tabs: list = field(default_factory=list)

    def launch(self, command, expect_title):
        outcome = launch(command, expect_title)
        if not outcome.ok:
            raise TaskFailed(outcome.evidence)
        hwnd = outcome.value["handle"]
        self._windows.append(hwnd)
        return hwnd

    def launch_notepad(self, name):
        path = self.directory / name
        path.write_text("")
        hwnd = self.launch(["notepad.exe", str(path)], name)
        self._notepad_tabs.append((hwnd, name))
        return hwnd

    def launch_chrome(self, expect_title):
        profile = self.directory / "chrome_profile"
        command = [CHROME, f"--user-data-dir={profile}", "--no-first-run",
                   "--no-default-browser-check", "--force-renderer-accessibility",
                   "--new-window", LINKS_PAGE.as_uri()]
        return self.launch(command, expect_title)

    def act(self, hwnd, primitive, selector=None, allow_uncertain=True, **params):
        outcome = run_primitive(primitive, hwnd, selector, **params)
        self.steps.append(StepRecord(primitive, outcome.status, outcome.evidence, outcome.observe_ms))
        failed = outcome.status in {"failed", "blocked"} or (outcome.status == "uncertain" and not allow_uncertain)
        if failed:
            raise TaskFailed(f"{primitive} {selector}: {outcome.status} - {outcome.evidence}")
        return outcome.value

    def state_of(self, hwnd, selector):
        match = resolve(observe(hwnd, include_static=True), selector)
        if match.control is None:
            raise TaskFailed(f"cannot find {selector}")
        return match.control.state

    def find_window(self, title_part, timeout=10):
        def find():
            return next((w for w in get_open_windows() if title_part.lower() in w["title"].lower()), None)
        window = wait_for(find, timeout)
        if window is None:
            raise TaskFailed(f'no window titled "{title_part}"')
        return window["handle"]

    def expect(self, condition, message):
        if not condition:
            raise TaskFailed(message)

    def adopt_new_windows(self, known_handles, title_parts):
        """Take ownership of windows an agent opened, so cleanup closes them."""
        for window in get_open_windows():
            if window["handle"] not in known_handles and any(t.lower() in window["title"].lower() for t in title_parts):
                self._windows.append(window["handle"])

    def cleanup(self):
        for hwnd, name in reversed(self._notepad_tabs):
            if win32gui.IsWindow(hwnd):
                close_notepad_tab(hwnd, name)
        for hwnd in reversed(self._windows):
            try:
                win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass
        wait_for(lambda: not any(win32gui.IsWindow(h) for h in self._windows), timeout=5)
        shutil.rmtree(self.directory, ignore_errors=True)
