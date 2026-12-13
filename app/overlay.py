import ctypes
import logging
import queue
import threading
import time
import tkinter as tk

from app import motion
from app.config import demo_mode
from app.console import OVERLAY_TITLE
from app.pointer import position, user32

logger = logging.getLogger(__name__)

KEY_COLOR = "#010203"  # drawn as transparent
CURSOR_FILL, CURSOR_EDGE, RIPPLE = "#ff7a00", "#ffffff", "#ff7a00"
SELECT_GREEN = "#00be5a"  # the colour of the chosen box in the annotated run image (marks.CHOSEN_COLOR)
ARROW = [(0, 0), (0, 17), (4, 13), (8, 21), (11, 20), (7, 12), (13, 12)]
FRAME_MS, RIPPLE_FRAMES, RIPPLE_RADIUS = 16, 12, 22
ARRIVAL_TIMEOUT = 5

GWL_EXSTYLE = -20
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x20, 0x80, 0x08000000
WDA_EXCLUDEFROMCAPTURE = 0x11
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79


class NullOverlay:
    """Does nothing; used when the overlay is switched off or cannot start."""

    def move_to(self, x, y):
        pass

    def pulse(self):
        pass

    def highlight(self, box, milliseconds):
        pass

    def hide(self):
        pass


class Overlay:
    """A click-through arrow, hidden from screen capture, that glides over the desktop on its own thread."""

    def __init__(self):
        self.commands = queue.Queue()
        self.ready = threading.Event()
        self.failed = None
        threading.Thread(target=self._run, daemon=True, name="cursor-overlay").start()
        self.ready.wait(5)
        if self.failed or not self.ready.is_set():
            raise RuntimeError(f"cursor overlay did not start: {self.failed}")

    def move_to(self, x, y):
        """Glide to a screen point and return once there."""
        arrived = threading.Event()
        self.commands.put(("move", (x, y), arrived))
        arrived.wait(ARRIVAL_TIMEOUT)

    def pulse(self):
        self.commands.put(("pulse", None, None))

    def highlight(self, box, milliseconds):
        """Outline a screen rectangle in selection green for `milliseconds`, then return."""
        done = threading.Event()
        self.commands.put(("highlight", (box, milliseconds), done))
        done.wait(milliseconds / 1000 + ARRIVAL_TIMEOUT)

    def hide(self):
        self.commands.put(("hide", None, None))

    def _run(self):
        try:
            self._build()
        except Exception as error:
            self.failed = error
            self.ready.set()
            return
        self.ready.set()
        self.root.after(FRAME_MS, self._frame)
        self.root.mainloop()

    def _build(self):
        self.root = tk.Tk()
        self.root.title(OVERLAY_TITLE)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=KEY_COLOR)
        self.root.attributes("-transparentcolor", KEY_COLOR)
        self.canvas = tk.Canvas(self.root, bg=KEY_COLOR, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.root.update_idletasks()
        self._cover_desktop()
        self.arrow = self.canvas.create_polygon(self._arrow_at(0, 0), fill=CURSOR_FILL, outline=CURSOR_EDGE, width=1.5, state="hidden")
        self.ripple = self.canvas.create_oval(0, 0, 0, 0, outline=RIPPLE, width=2, state="hidden")
        self.box = self.canvas.create_rectangle(0, 0, 0, 0, outline=SELECT_GREEN, fill=SELECT_GREEN, stipple="gray25", width=4, state="hidden")
        self.box_until, self.box_done = 0, None
        self.at = None
        self.glide = None
        self.rings = 0

    def _cover_desktop(self):
        hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        x, y = user32.GetSystemMetrics(SM_XVIRTUALSCREEN), user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        width, height = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN), user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        if not demo_mode():  # hidden from capture so the agent never sees it; a demo recording needs it visible
            user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
        self.root.geometry(f"{width}x{height}{x:+d}{y:+d}")
        user32.SetWindowPos(hwnd, -1, x, y, width, height, 0x0010)  # topmost, no activation
        self.origin = (x, y)
        self.root.update()
        drawn = self.canvas.winfo_width()
        self.scale = drawn / width if drawn > 100 else 1.0  # Tk may draw in scaled units

    def _frame(self):
        try:
            while True:
                self._command(*self.commands.get_nowait())
        except queue.Empty:
            pass
        self._advance_glide()
        self._advance_ripple()
        self._advance_box()
        self.root.after(FRAME_MS, self._frame)

    def _command(self, name, value, arrived):
        if name == "move":
            self._start_glide(value, arrived)
        elif name == "pulse":
            self.rings = RIPPLE_FRAMES
        elif name == "highlight":
            box, milliseconds = value
            left, top = self._local(box[0], box[1])
            right, bottom = self._local(box[2], box[3])
            self.canvas.coords(self.box, left, top, right, bottom)
            self.canvas.itemconfigure(self.box, state="normal")
            self.canvas.tag_lower(self.box)
            self.box_until, self.box_done = time.monotonic() + milliseconds / 1000, arrived
        elif name == "hide":
            self.canvas.itemconfigure(self.box, state="hidden")
            self.canvas.itemconfigure(self.arrow, state="hidden")
            self.canvas.itemconfigure(self.ripple, state="hidden")
            self.at = self.glide = None

    def _start_glide(self, target, arrived):
        if self.at is None:
            self.at = position()
            self.canvas.itemconfigure(self.arrow, state="normal")
        self.glide = (self.at, target, time.monotonic(), motion.glide_seconds(self.at, target), arrived)

    def _advance_glide(self):
        if not self.glide:
            return
        start, end, began, seconds, arrived = self.glide
        progress = (time.monotonic() - began) / seconds
        self.at = motion.path_point(start, end, motion.ease(progress)) if progress < 1 else end
        self._draw_arrow(*self.at)
        if progress >= 1:
            self.glide = None
            arrived.set()

    def _advance_box(self):
        if self.box_done and time.monotonic() >= self.box_until:
            self.canvas.itemconfigure(self.box, state="hidden")
            self.box_done.set()
            self.box_done = None

    def _advance_ripple(self):
        if not self.rings:
            self.canvas.itemconfigure(self.ripple, state="hidden")
            return
        radius = RIPPLE_RADIUS * (1 - self.rings / RIPPLE_FRAMES) + 4
        x, y = self._local(*self.at)
        self.canvas.coords(self.ripple, x - radius, y - radius, x + radius, y + radius)
        self.canvas.itemconfigure(self.ripple, state="normal")
        self.canvas.tag_raise(self.arrow)
        self.rings -= 1

    def _draw_arrow(self, x, y):
        self.canvas.coords(self.arrow, *self._arrow_at(x, y))
        self.canvas.tag_raise(self.arrow)

    def _arrow_at(self, x, y):
        left, top = self._local(x, y)
        return [coordinate for dx, dy in ARROW for coordinate in (left + dx * self.scale, top + dy * self.scale)]

    def _local(self, x, y):
        return (x - self.origin[0]) * self.scale, (y - self.origin[1]) * self.scale


_overlay = None


def get_overlay(enabled=True):
    """The shared overlay, started on first use; a no-op one when disabled or when it cannot start."""
    global _overlay
    if _overlay is None:
        try:
            _overlay = Overlay() if enabled else NullOverlay()
        except Exception as error:
            logger.warning("cursor_overlay_unavailable error=%s", error)
            _overlay = NullOverlay()
    return _overlay
