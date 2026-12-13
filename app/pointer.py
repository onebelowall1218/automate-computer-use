from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import time

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # screen pixels, as UI Automation and screen capture report them
except (OSError, AttributeError):
    pass  # already set by the host process

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
LEFT_DOWN, LEFT_UP, WHEEL = 0x0002, 0x0004, 0x0800
KEY_UP, KEY_UNICODE = 0x0002, 0x0004
VK_CONTROL, VK_RETURN, VK_A, VK_LWIN, VK_ESCAPE = 0x11, 0x0D, 0x41, 0x5B, 0x1B
SW_RESTORE = 9
GA_ROOTOWNER = 3
WHEEL_NOTCH = 120
CLICK_PAUSE, KEY_PAUSE, FOCUS_PAUSE = 0.05, 0.02, 0.15
DRAG_STEPS, DRAG_PAUSE = 20, 0.015
MAX_TYPED_CHARS = 300


class PointerError(RuntimeError):
    """The pointer cannot act safely here; the caller may fall back to another way."""


class _Mouse(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_void_p)]


class _Key(ctypes.Structure):
    _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_void_p)]


class _Union(ctypes.Union):
    _fields_ = [("mouse", _Mouse), ("key", _Key)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _Union)]


def _send(*inputs):
    array = (_Input * len(inputs))(*inputs)
    if user32.SendInput(len(inputs), array, ctypes.sizeof(_Input)) != len(inputs):
        raise PointerError("Windows rejected the input (a window with higher privileges may be in front)")


def _mouse(flags, data=0):
    return _Input(INPUT_MOUSE, _Union(mouse=_Mouse(0, 0, data, flags, 0, None)))


def _key(vk=0, scan=0, flags=0):
    return _Input(INPUT_KEYBOARD, _Union(key=_Key(vk, scan, flags, 0, None)))


def position():
    point = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    return point.x, point.y


@contextmanager
def keep_user_pointer():
    """Put the user's own pointer back where it was after acting."""
    home = position()
    try:
        yield
    finally:
        user32.SetCursorPos(*home)


def root_window(x, y):
    """The top-level window (with its owned popups) under a screen point, or 0."""
    child = user32.WindowFromPoint(wintypes.POINT(x, y))
    return user32.GetAncestor(child, GA_ROOTOWNER) if child else 0


def user32_window_rect(hwnd):
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def bring_to_front(hwnd):
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(FOCUS_PAUSE)
    if not is_front(hwnd):
        user32.SetForegroundWindow(hwnd)
        time.sleep(FOCUS_PAUSE)
    if not is_front(hwnd):  # Windows refuses focus to a background process; borrow the focused window's input queue
        mine, theirs = kernel32.GetCurrentThreadId(), user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
        user32.AttachThreadInput(mine, theirs, True)
        user32.SetForegroundWindow(hwnd)
        user32.AttachThreadInput(mine, theirs, False)
        time.sleep(FOCUS_PAUSE)


def is_front(hwnd):
    return user32.GetAncestor(user32.GetForegroundWindow(), GA_ROOTOWNER) == user32.GetAncestor(hwnd, GA_ROOTOWNER)


def click(x, y, hwnd):
    """Left-click a screen point, but only if the target window is what is really under it."""
    bring_to_front(hwnd)
    if root_window(x, y) != user32.GetAncestor(hwnd, GA_ROOTOWNER):
        raise PointerError(f"another window covers ({x}, {y})")
    with keep_user_pointer():
        user32.SetCursorPos(x, y)
        _send(_mouse(LEFT_DOWN))
        time.sleep(CLICK_PAUSE)
        _send(_mouse(LEFT_UP))


def drag(start, end, hwnd):
    """Press at `start`, move to `end` in small steps like a hand would, release; only if the target window is under the start."""
    bring_to_front(hwnd)
    if not is_front(hwnd):
        raise PointerError("the window could not be brought to the front, so the drag would not register")
    if root_window(*start) != user32.GetAncestor(hwnd, GA_ROOTOWNER):
        raise PointerError(f"another window covers {start}")
    with keep_user_pointer():
        user32.SetCursorPos(*start)
        _send(_mouse(LEFT_DOWN))
        time.sleep(DRAG_PAUSE * 4)  # let the app register the press before the pointer moves
        try:
            for step in range(1, DRAG_STEPS + 1):
                user32.SetCursorPos(*(round(a + (b - a) * step / DRAG_STEPS) for a, b in zip(start, end)))
                time.sleep(DRAG_PAUSE)
        finally:
            _send(_mouse(LEFT_UP))  # never leave the button held


def type_text(text):
    """Replace the focused field's text, typing one character at a time like a person."""
    _send(_key(VK_CONTROL), _key(VK_A), _key(VK_A, flags=KEY_UP), _key(VK_CONTROL, flags=KEY_UP))
    for character in text[:MAX_TYPED_CHARS]:
        code = ord(character)
        _send(_key(scan=code, flags=KEY_UNICODE), _key(scan=code, flags=KEY_UNICODE | KEY_UP))
        time.sleep(KEY_PAUSE)


def press_enter():
    _send(_key(VK_RETURN), _key(VK_RETURN, flags=KEY_UP))


def press_escape():
    _send(_key(VK_ESCAPE), _key(VK_ESCAPE, flags=KEY_UP))


def press_windows_key():
    _send(_key(VK_LWIN), _key(VK_LWIN, flags=KEY_UP))


def wheel(x, y, hwnd, notches):
    """Scroll with the mouse wheel over a point; negative notches scroll down."""
    bring_to_front(hwnd)
    if root_window(x, y) != user32.GetAncestor(hwnd, GA_ROOTOWNER):
        raise PointerError(f"another window covers ({x}, {y})")
    with keep_user_pointer():
        user32.SetCursorPos(x, y)
        _send(_mouse(WHEEL, ctypes.c_ulong(notches * WHEEL_NOTCH & 0xFFFFFFFF).value))
