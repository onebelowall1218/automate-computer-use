import base64
from io import BytesIO

import mss
import mss.tools
from PIL import Image, ImageChops

MODEL_IMAGE_SIZE = (1280, 720)


def capture_png() -> bytes:
    """Capture the full virtual desktop as PNG bytes."""
    with mss.mss() as screen:
        shot = screen.grab(screen.monitors[0])
        return mss.tools.to_png(shot.rgb, shot.size)


def capture_origin():
    """Top-left of the virtual desktop in screen coordinates (negative with a monitor left of or above the main one)."""
    with mss.mss() as screen:
        monitor = screen.monitors[0]
        return monitor["left"], monitor["top"]


def desktop_size():
    with mss.mss() as screen:
        return screen.monitors[0]["width"], screen.monitors[0]["height"]


def changed(before, after, rect, origin=(0, 0), threshold=12):
    """Whether the pixels inside `rect` differ noticeably between two desktop PNGs."""
    box = tuple(int(v) for v in (rect[0] - origin[0], rect[1] - origin[1], rect[2] - origin[0], rect[3] - origin[1]))
    a, b = (Image.open(BytesIO(png)).convert("L").crop(box) for png in (before, after))
    return ImageChops.difference(a, b).point(lambda value: 255 if value > threshold else 0).getbbox() is not None


def encode_for_model(png: bytes, max_size=MODEL_IMAGE_SIZE) -> str:
    """Downscale a PNG to keep model requests under the endpoint's body limit."""
    image = Image.open(BytesIO(png))
    image.thumbnail(max_size, Image.Resampling.LANCZOS)
    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return base64.b64encode(buffer.getvalue()).decode("ascii")
