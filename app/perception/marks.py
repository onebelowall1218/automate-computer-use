import base64
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from app.screen import MODEL_IMAGE_SIZE

MARK_COLOR, TEXT_COLOR = (255, 0, 80), (0, 120, 255)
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


def draw_marks(image, elements, origin, scale):
    """Numbered boxes on a copy of `image`; element boxes are desktop pixels, `scale` maps them to this image."""
    marked = image.copy()
    canvas, font = ImageDraw.Draw(marked), _font()
    for element in elements:
        left, top, right, bottom = ((element.bbox[0] - origin[0]) * scale, (element.bbox[1] - origin[1]) * scale,
                                    (element.bbox[2] - origin[0]) * scale, (element.bbox[3] - origin[1]) * scale)
        color = MARK_COLOR if element.interactive else TEXT_COLOR
        canvas.rectangle((left, top, right, bottom), outline=color, width=1)
        tag = str(element.id)
        width = canvas.textlength(tag, font=font) + 4
        tag_top = max(0, top - FONT_SIZE - 3)  # above the box, so the element's own text stays readable
        canvas.rectangle((left, tag_top, left + width, tag_top + FONT_SIZE + 3), fill=color)
        canvas.text((left + 2, tag_top), tag, fill="white", font=font)
    return marked


def _font():
    try:
        return ImageFont.load_default(size=FONT_SIZE)
    except TypeError:
        return ImageFont.load_default()
