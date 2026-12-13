import base64
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from app.screen import MODEL_IMAGE_SIZE

MARK_COLOR, TEXT_COLOR = (255, 0, 80), (0, 120, 255)
CHOSEN_COLOR, CHOSEN_FILL = (0, 190, 90), 70  # the green of a selection: a thick outline and a see-through fill
CHOSEN_WIDTH = 4
FONT_SIZE = 13


def model_image(png, max_size=MODEL_IMAGE_SIZE):
    """The screenshot at the size models receive it, and its scale against the original."""
    image = Image.open(BytesIO(png)).convert("RGB")
    full_width = image.width
    image.thumbnail(max_size, Image.Resampling.LANCZOS)
    return image, image.width / full_width


def encode(image):
    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def draw_marks(image, elements, origin, scale, chosen=None):
    """Numbered boxes on a copy of `image`; element boxes are desktop pixels, `scale` maps them to this image.

    The `chosen` element is drawn last in green, so it reads as the selected one.
    """
    marked = image.convert("RGBA")
    font = _font()
    for element in elements:
        if element is not chosen:
            _mark(marked, element, origin, scale, font, MARK_COLOR if element.interactive else TEXT_COLOR)
    if chosen is not None:
        _mark(marked, chosen, origin, scale, font, CHOSEN_COLOR, CHOSEN_WIDTH, CHOSEN_FILL)
    return marked.convert("RGB")


def _mark(image, element, origin, scale, font, color, width=1, fill=0):
    box = ((element.bbox[0] - origin[0]) * scale, (element.bbox[1] - origin[1]) * scale,
           (element.bbox[2] - origin[0]) * scale, (element.bbox[3] - origin[1]) * scale)
    if fill:
        layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
        ImageDraw.Draw(layer).rectangle(box, fill=color + (fill,))
        image.alpha_composite(layer)
    canvas = ImageDraw.Draw(image)
    canvas.rectangle(box, outline=color, width=width)
    tag = str(element.id)
    tag_width = canvas.textlength(tag, font=font) + 4
    tag_top = max(0, box[1] - FONT_SIZE - 3)  # above the box, so the element's own text stays readable
    canvas.rectangle((box[0], tag_top, box[0] + tag_width, tag_top + FONT_SIZE + 3), fill=color)
    canvas.text((box[0] + 2, tag_top), tag, fill="white", font=font)


def _font():
    try:
        return ImageFont.load_default(size=FONT_SIZE)
    except TypeError:
        return ImageFont.load_default()
