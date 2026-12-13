from abc import ABC, abstractmethod
import logging
import os

from app import motion, pointer
from app.config import highlight_ms, load_env
from app.overlay import get_overlay
from app.pointer import PointerError

logger = logging.getLogger(__name__)

WHEEL_NOTCHES = 3
SCREEN = (-32768, -32768, 32767, 32767)
POINT_HALF = 28  # half the side of the box shown around a clicked point that has no element box


class Actuator(ABC):
    """How a primitive reaches the control: through UI Automation patterns, or like a person with a pointer."""

    can_point = False  # whether it can click an arbitrary screen point

    def click_at(self, x, y, hwnd, label, box=None):
        raise PointerError("clicking a screen point needs the pointer actuator")

    def drag_at(self, start, end, hwnd, label):
        raise PointerError("dragging needs the pointer actuator")

    @abstractmethod
    def perform(self, primitive, context):
        """Act on `context.control`; return what the primitive's verify step needs."""

    def close(self):
        """Called when a run ends or pauses."""


class PatternActuator(Actuator):
    """Calls the control's UI Automation pattern directly."""

    def perform(self, primitive, context):
        if primitive.perform is None:
            raise PointerError(f"{primitive.name} needs the pointer actuator")
        return primitive.perform(context.control.element, **context.params)


class PointerActuator(Actuator):
    """Glides the overlay cursor to the control, then clicks, types or scrolls with real input."""

    can_point = True

    def __init__(self, overlay=None, notify=None, fallback=None):
        self.overlay = overlay or get_overlay(os.environ.get("CURSOR_OVERLAY", "1") != "0")
        self.notify = notify or (lambda *args, **kwargs: None)
        self.fallback = fallback or PatternActuator()
        self.handlers = {"set_toggle": self._toggle, "expand": self._expand, "collapse": self._collapse,
                         "set_value": self._type, "scroll": self._scroll, "submit": self._submit}

    def perform(self, primitive, context):
        if primitive.name == "read":
            return self.fallback.perform(primitive, context)
        handler = self.handlers.get(primitive.name, self._click)
        try:
            return handler(primitive, context)
        except PointerError as error:
            logger.warning("pointer_fallback primitive=%s control=%s error=%s", primitive.name, context.control.name, error)
            self.notify("pointer_fallback", reason=str(error))
            return self.fallback.perform(primitive, context)

    def close(self):
        self.overlay.hide()

    def click_at(self, x, y, hwnd, label, box=None):
        pointer.bring_to_front(hwnd)
        self.notify("cursor", x=x, y=y, label=label)
        self.overlay.move_to(x, y)
        self._flash(box or (x - POINT_HALF, y - POINT_HALF, x + POINT_HALF, y + POINT_HALF))
        self.overlay.pulse()
        pointer.click(x, y, hwnd)

    def drag_at(self, start, end, hwnd, label):
        pointer.bring_to_front(hwnd)
        self.notify("cursor", x=start[0], y=start[1], label=label)
        self.overlay.move_to(*start)
        self._flash((min(start[0], end[0]), min(start[1], end[1]), max(start[0], end[0]), max(start[1], end[1])))
        pointer.drag(start, end, hwnd)
        self.overlay.move_to(*end)

    def _aim(self, context):
        """Glide to the control's centre and return the point; PointerError when it cannot be reached."""
        control = context.control
        pointer.bring_to_front(context.hwnd)  # first: a minimized window has no on-screen rectangle
        rect = pointer.user32_window_rect(context.hwnd)
        point = motion.click_point(control.rectangle, rect, SCREEN)
        if point is None:
            raise PointerError("the control is not visible on screen")
        self.notify("cursor", x=point[0], y=point[1], label=control.name or control.automation_id or control.control_type)
        self.overlay.move_to(*point)
        self._flash(motion.intersect(control.rectangle, rect) or control.rectangle)
        return point

    def _flash(self, box):
        """Outline what is about to be acted on, when highlighting is on (HIGHLIGHT_MS or demo mode)."""
        milliseconds = highlight_ms()
        if milliseconds:
            self.overlay.highlight(box, milliseconds)

    def _click(self, primitive, context):
        point = self._aim(context)
        self.overlay.pulse()
        pointer.click(*point, context.hwnd)

    def _toggle(self, primitive, context):
        from app.primitives import _toggle_state
        if _toggle_state(context.control.element) != ("on" if context.params["on"] else "off"):
            self._click(primitive, context)

    def _expand(self, primitive, context):
        from app.primitives import _expand_state
        if _expand_state(context.control.element) != "expanded":
            self._click(primitive, context)

    def _collapse(self, primitive, context):
        from app.primitives import _expand_state
        if _expand_state(context.control.element) != "collapsed":
            self._click(primitive, context)

    def _type(self, primitive, context):
        self._click(primitive, context)
        pointer.type_text(context.params["text"])

    def _submit(self, primitive, context):
        self._click(primitive, context)
        pointer.press_enter()

    def _scroll(self, primitive, context):
        from app.primitives import _scroll_percent
        before = _scroll_percent(context.control.element)
        point = self._aim(context)
        pointer.wheel(*point, context.hwnd, -WHEEL_NOTCHES if context.params["direction"] == "down" else WHEEL_NOTCHES)
        return before


ACTUATORS = {"pattern": PatternActuator, "pointer": PointerActuator}
DEFAULT_ACTUATOR = "pointer"


def create_actuator(notify=None) -> Actuator:
    """The actuator named by ACTUATOR in .env: 'pointer' (default) or 'pattern'."""
    load_env()
    kind = ACTUATORS[os.environ.get("ACTUATOR", DEFAULT_ACTUATOR)]
    return kind(notify=notify) if kind is PointerActuator else kind()
