import base64
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from app import pointer
from app.screen import capture_origin, desktop_size

POINT = "system_point"
POINT_HERE, POINT_CANCEL = "point_here", "point_cancel"
GRIDS = ((6, 4), (4, 4), (3, 3))  # columns x rows at each zoom level
GOOD_ENOUGH = 90  # px: a cell this small is a precise enough click target
VIEW_WIDTH, VIEW_HEIGHT = 1280, 720
LINE_COLOR, LABEL_COLOR = (255, 0, 80), (255, 255, 0)
POINT_GUIDANCE = ("A grid is drawn over part of the screen. Choose the cell that contains the exact spot to click for the next step "
                  "(see llm_advice, if any, for where it is). Earlier clicks are in the history: a second click usually targets a different "
                  "spot, such as a destination. Choose point_here only if the centre of the whole shown area is the right spot.")
POINT_LABEL = "Click a spot that has no listed control (a game board, canvas, map or picture); you will then pick it on a zoomed grid"


def point_choices():
    """Offered only when the actuator can really point (see Actuator.can_point)."""
    return [{"id": POINT, "action": "point", "label": POINT_LABEL, "control_id": None, "requires_input": False}]


def grid_cells(rect, columns, rows):
    """Cell label -> (left, top, right, bottom); the cells tile `rect` exactly, labelled A1 (top left) onwards."""
    left, top, right, bottom = rect
    xs = [left + (right - left) * i // columns for i in range(columns + 1)]
    ys = [top + (bottom - top) * j // rows for j in range(rows + 1)]
    return {f"{chr(65 + i)}{j + 1}": (xs[i], ys[j], xs[i + 1], ys[j + 1]) for j in range(rows) for i in range(columns)}


def centre(rect):
    return (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2


def draw_grid(png, rect, cells, origin=(0, 0)):
    """The part of the desktop image inside `rect` with the labelled grid drawn on it, as base64 PNG."""
    shot = Image.open(BytesIO(png)).convert("RGB")
    box = tuple(int(v) for v in (rect[0] - origin[0], rect[1] - origin[1], rect[2] - origin[0], rect[3] - origin[1]))
    view = shot.crop(box)
    scale = min(VIEW_WIDTH / view.width, VIEW_HEIGHT / view.height)
    view = view.resize((max(1, round(view.width * scale)), max(1, round(view.height * scale))), Image.Resampling.LANCZOS)
    canvas, font = ImageDraw.Draw(view), _font(max(14, view.height // 24))
    for label, (left, top, right, bottom) in cells.items():
        x0, y0, x1, y1 = ((left - rect[0]) * scale, (top - rect[1]) * scale, (right - rect[0]) * scale, (bottom - rect[1]) * scale)
        canvas.rectangle((x0, y0, x1, y1), outline=LINE_COLOR, width=2)
        canvas.text((x0 + 4, y0 + 2), label, fill=LABEL_COLOR, font=font, stroke_width=2, stroke_fill=(0, 0, 0))
    buffer = BytesIO()
    view.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def choose_point(ask, png, window_rect, instruction, history, origin=None):
    """Zoom in on a window with the decision model choosing grid cells; returns the screen point, or None if it backs out."""
    origin = origin or capture_origin()
    area = window_rect
    for level, (columns, rows) in enumerate(GRIDS, 1):
        cells = grid_cells(area, columns, rows)
        criteria = {label: f"Cell {label}" for label in cells} | {POINT_HERE: "The centre of the shown area is right", POINT_CANCEL: "None of this: go back"}
        state = {"instruction": instruction, "previous_actions_and_observations": history, "point_guidance": POINT_GUIDANCE, "zoom_level": level}
        choice, _ = ask(draw_grid(png, area, cells, origin), "point_selection", state, "Pick the cell to click.", criteria)
        if choice == POINT_CANCEL:
            return None
        if choice == POINT_HERE:
            break
        area = cells[choice]
        if max(area[2] - area[0], area[3] - area[1]) <= GOOD_ENOUGH:
            break
    return centre(area)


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


def _font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()
