import time

from app import pointer
from app.primitives import Outcome, run_primitive, wait_for
from app.selectors import Selector
from app.windows import find_shell_window, get_open_windows

TASKBAR_CLASS = "Shell_TrayWnd"
START_BUTTON = Selector(control_type="Button", automation_id="StartButton")
START_SECONDS, RESULTS_SECONDS, APPEAR_SECONDS = 1.0, 1.0, 15
RISKY_APPS = ("cmd", "command prompt", "powershell", "terminal", "regedit", "registry", "services", "task manager")


def open_app(name, actuator=None, approved=False):
    """Open an app the way a person does: click Start, type its name, press Enter, wait for its window."""
    if not approved and any(risky in name.lower() for risky in RISKY_APPS):
        return Outcome("blocked", f'"{name}" can change the system')

    known = {window["window_id"] for window in get_open_windows()}
    _open_start(actuator)
    time.sleep(START_SECONDS)
    pointer.type_text(name)
    time.sleep(RESULTS_SECONDS)
    pointer.press_enter()

    def appeared():
        return next((w for w in get_open_windows() if w["window_id"] not in known and name.lower() in w["title"].lower()), None)

    window = wait_for(appeared, APPEAR_SECONDS)
    if window is None:
        pointer.press_escape()
        return Outcome("failed", f'no new window titled "{name}" appeared')
    return Outcome("ok", f'window "{window["title"]}" appeared', value=window)


def _open_start(actuator):
    """Click the taskbar's Start button; if that is not possible, press the Windows key."""
    taskbar = find_shell_window(TASKBAR_CLASS)
    outcome = run_primitive("click", taskbar["handle"], START_BUTTON, actuator=actuator) if taskbar else None
    if outcome is None or outcome.status not in {"ok", "uncertain"}:
        pointer.press_windows_key()
