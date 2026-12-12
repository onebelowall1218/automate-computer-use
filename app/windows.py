import ctypes
import hashlib
import hmac
import secrets

from pywinauto import Desktop

from app.console import CONSOLE_TITLE, OVERLAY_TITLE

PATTERN_NAMES = [
    "invoke", "value", "text", "selection_item", "toggle",
    "expand_collapse", "selection", "scroll", "range_value",
]
HIDDEN_KEYS = {"handle", "hwnd", "native_handle"}
SHELL_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW"}  # taskbar and desktop, not apps

_WINDOW_ID_SECRET = secrets.token_bytes(32)


def make_window_id(hwnd: int, process_id: int) -> str:
    """Return a process-scoped identifier that does not reveal the HWND."""
    message = f"{hwnd}:{process_id}".encode("ascii")
    digest = hmac.new(_WINDOW_ID_SECRET, message, hashlib.sha256).hexdigest()
    return f"win_{digest[:16]}"


def public_window(window):
    return {key: value for key, value in window.items() if key not in HIDDEN_KEYS}


def public_control_snapshot(snapshot):
    public = public_window(snapshot)
    public["controls"] = [public_window(control) for control in snapshot.get("controls", [])]
    return public


def get_open_windows():
    windows = []
    for window in Desktop(backend="uia").windows():
        try:
            if not window.is_visible() or window.window_text() in {CONSOLE_TITLE, OVERLAY_TITLE}:
                continue
            info = window.element_info
            windows.append({
                "window_id": make_window_id(window.handle, info.process_id),
                "handle": window.handle,
                "title": window.window_text(),
                "class_name": info.class_name,
                "process_id": info.process_id,
                "rectangle": _rectangle_dict(window.rectangle()),
            })
        except Exception:
            continue
    return windows


def find_shell_window(class_name):
    """A taskbar or desktop window by class, for acting on it directly (never offered as an app window)."""
    return next((w for w in get_open_windows() if w["class_name"] == class_name), None)


def match_windows(title_part, windows=None):
    """Visible windows whose title contains the text, ignoring case."""
    windows = get_open_windows() if windows is None else windows
    needle = (title_part or "").lower()
    return [window for window in windows if needle and needle in window["title"].lower()]


def resolve_window_id(window_id: str):
    """Resolve an opaque ID against the current visible window snapshot."""
    if not isinstance(window_id, str) or not window_id.isascii():
        return None
    return next(
        (w for w in get_open_windows() if hmac.compare_digest(w["window_id"], window_id)),
        None,
    )


def get_window_controls(hwnd: int):
    window = Desktop(backend="uia").window(handle=hwnd)
    if not window.exists():
        return {"error": "Window not found", "controls": []}

    info = window.element_info
    elements = window.descendants()
    controls = []
    for index, element in enumerate(elements):
        try:
            controls.append(_describe_control(index, element))
        except Exception:
            continue

    return {
        "window": window.window_text(),
        "window_id": make_window_id(hwnd, info.process_id),
        "handle": hwnd,
        "process_id": info.process_id,
        "class_name": info.class_name,
        "total_discovered": len(elements),
        "controls": controls,
    }


def get_active_window_controls():
    return get_window_controls(ctypes.windll.user32.GetForegroundWindow())


def get_supported_patterns(element):
    patterns = {}
    for name in PATTERN_NAMES:
        try:
            patterns[name] = getattr(element, f"iface_{name}") is not None
        except Exception:
            patterns[name] = False
    return patterns


def _describe_control(index, element):
    info = element.element_info
    return {
        "id": index,
        "name": info.name,
        "control_type": info.control_type,
        "class_name": info.class_name,
        "automation_id": info.automation_id,
        "enabled": element.is_enabled(),
        "visible": element.is_visible(),
        "rectangle": _rectangle_dict(element.rectangle()),
        "supported_patterns": get_supported_patterns(element),
    }


def _rectangle_dict(rectangle):
    return {
        "left": rectangle.left,
        "top": rectangle.top,
        "right": rectangle.right,
        "bottom": rectangle.bottom,
    }
