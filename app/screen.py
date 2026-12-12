import base64
from io import BytesIO

import mss
import mss.tools
from PIL import Image

MODEL_IMAGE_SIZE = (1280, 720)


def capture_png() -> bytes:
    """Capture the full virtual desktop as PNG bytes."""
    with mss.mss() as screen:
        shot = screen.grab(screen.monitors[0])
        return mss.tools.to_png(shot.rgb, shot.size)


def encode_for_model(png: bytes, max_size=MODEL_IMAGE_SIZE) -> str:
    """Downscale a PNG to keep model requests under the endpoint's body limit."""
    image = Image.open(BytesIO(png))
    image.thumbnail(max_size, Image.Resampling.LANCZOS)
    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return base64.b64encode(buffer.getvalue()).decode("ascii")
