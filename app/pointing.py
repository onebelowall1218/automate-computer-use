from app import pointer
from app.screen import capture_origin, desktop_size

POINT, DRAG = "system_point", "system_drag"
POINT_LABEL = "Click a spot that has no listed control (a game board, canvas, map or picture); you will then pick it from numbered boxes on the screen"


DRAG_LABEL = "Press and drag from one spot to another (draw a shape or line, move or resize something); you will pick both spots from numbered boxes on the screen"


def point_choices():
    """Offered only when the actuator can really point (see Actuator.can_point)."""
    return [{"id": POINT, "action": "point", "label": POINT_LABEL, "control_id": None, "requires_input": False},
            {"id": DRAG, "action": "drag", "label": DRAG_LABEL, "control_id": None, "requires_input": False}]


def window_area(window):
    """The visible part of a window on the desktop image, as screen coordinates."""
    left, top, right, bottom = pointer.user32_window_rect(window["handle"])
    origin = capture_origin()
    width, height = desktop_size()
    return max(left, origin[0]), max(top, origin[1]), min(right, origin[0] + width), min(bottom, origin[1] + height)


def control_at(controls, point):
    """The smallest listed control whose rectangle contains the point, or None."""
    inside = [c for c in controls if c.rectangle[0] <= point[0] < c.rectangle[2] and c.rectangle[1] <= point[1] < c.rectangle[3]]
    return min(inside, key=lambda c: (c.rectangle[2] - c.rectangle[0]) * (c.rectangle[3] - c.rectangle[1]), default=None)
