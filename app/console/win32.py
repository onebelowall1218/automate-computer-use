import ctypes

from app.config import demo_mode

user32 = ctypes.windll.user32

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x80
WS_EX_APPWINDOW = 0x40000
WDA_EXCLUDEFROMCAPTURE = 0x11


def window_handle(root):
    return user32.GetParent(root.winfo_id())


def make_unobtrusive(root):
    """No taskbar entry, and invisible to screen capture so the agent never sees it."""
    hwnd = window_handle(root)
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
    if not demo_mode():
        user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)


def foreground_window():
    return user32.GetForegroundWindow()


def restore_foreground(hwnd):
    if hwnd and user32.IsWindow(hwnd):
        user32.SetForegroundWindow(hwnd)
