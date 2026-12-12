import math

MIN_SECONDS, MAX_SECONDS, PIXELS_PER_SECOND = 0.25, 0.7, 2500
MAX_BEND = 60  # sideways curve of the glide, in pixels
EDGE_MARGIN = 2


def ease(t):
    """Ease-in-out cubic: slow start, fast middle, soft landing."""
    t = min(max(t, 0.0), 1.0)
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def glide_seconds(start, end):
    """Longer trips take longer, within sensible limits."""
    return min(MAX_SECONDS, max(MIN_SECONDS, math.dist(start, end) / PIXELS_PER_SECOND))


def path_point(start, end, t, bend=1.0):
    """A point on a gentle curve from start to end; t is already eased (0..1)."""
    (x0, y0), (x1, y1) = start, end
    length = math.dist(start, end) or 1.0
    offset = min(MAX_BEND, length / 6) * bend
    cx = (x0 + x1) / 2 - (y1 - y0) / length * offset
    cy = (y0 + y1) / 2 + (x1 - x0) / length * offset
    u = 1 - t
    return (u * u * x0 + 2 * u * t * cx + t * t * x1, u * u * y0 + 2 * u * t * cy + t * t * y1)


def intersect(rect, bounds):
    """Overlap of two (left, top, right, bottom) rectangles, or None."""
    left, top = max(rect[0], bounds[0]), max(rect[1], bounds[1])
    right, bottom = min(rect[2], bounds[2]), min(rect[3], bounds[3])
    return (left, top, right, bottom) if right - left > EDGE_MARGIN and bottom - top > EDGE_MARGIN else None


def click_point(control_rect, *bounds):
    """Centre of the part of the control that is inside every bounding rectangle, or None when none is."""
    visible = control_rect
    for limit in bounds:
        visible = intersect(visible, limit) if visible else None
    if visible is None:
        return None
    return ((visible[0] + visible[2]) // 2, (visible[1] + visible[3]) // 2)
