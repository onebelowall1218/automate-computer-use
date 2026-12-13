from contextlib import nullcontext
import json
import logging
import re
from types import SimpleNamespace

from pydantic import BaseModel, Field

from app.models.errors import GUARDED_ERRORS, ModelError
from app.perception.elements import Element, clip

logger = logging.getLogger(__name__)

SYSTEM = ("Reply with JSON {\"found\": bool, \"label\": str, \"box\": [left, top, right, bottom]}. Image 1 is a screenshot, image 2 is the same "
          "screenshot with numbered boxes. The element the next step must act on has NO numbered box. Find it in image 1 and give a tight "
          "box around it in image 1 pixels (origin top left), plus its visible text or a two-word description as label. "
          "found=false and an empty box if it is not on screen.")


class Located(BaseModel):
    found: bool = False
    label: str = ""
    box: list[int] = Field(default_factory=list)


def find_missing(llm, scene, instruction, images, image_size, scale, run=None):
    """Ask a vision model for the one element that has no box; returns an Element in desktop pixels, or None.

    With a `run` the call is a recorded step, so its model, tokens and time reach the journal and metrics.
    """
    user = f"Next step: {instruction}\nImage 1 size: {image_size[0]}x{image_size[1]}."
    try:
        with run.step("vision_find") if run else nullcontext(SimpleNamespace()) as step:
            located, reply = _ask(llm, user, images)
            step.model, step.input_tokens, step.output_tokens = reply.model or str(llm.provider), reply.prompt_tokens, reply.output_tokens
            step.label = located.label or "not found"
    except GUARDED_ERRORS as error:
        logger.warning("perception_vlm_failed error=%s", " ".join(str(error).split())[:300])
        return None
    box = _desktop_box(located, scene, image_size, scale)
    return Element("vlm", located.label.strip(), box, 1.0, "vlm") if box else None


def _ask(llm, user, images):
    """One call, parsed leniently: the VLM's JSON often ends in junk or uses curly quotes, and a repair retry only costs rate limit."""
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
    reply = llm.provider.complete(messages, Located, images)
    return parse_located(reply.text), reply


def parse_located(text):
    """The first JSON object in the reply (curly quotes straightened, trailing junk ignored); failing that, the first 4-number list."""
    cleaned = text.replace("\u201d", '"').replace("\u201c", '"')
    try:
        value, _ = json.JSONDecoder().raw_decode(cleaned[cleaned.index("{"):])
        return Located.model_validate(value)
    except (ValueError, TypeError):
        pass
    numbers = re.search(r"\[\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*\]", cleaned)
    if not numbers:
        raise ModelError(f"vision model reply was not usable: {text[:120]!r}")
    label, found = re.search(r'"label"\s*:\s*"([^"]*)"', cleaned), re.search(r'found"?\s*:\s*(true|false)', cleaned)
    return Located(found=not found or found.group(1) == "true", label=label.group(1) if label else "", box=[int(n) for n in numbers.groups()])


def _desktop_box(located, scene, image_size, scale):
    if not located.found or len(located.box) != 4:
        return None
    left, top, right, bottom = clip(tuple(located.box), *image_size)
    if right <= left or bottom <= top:
        return None
    return (round(left / scale) + scene.origin[0], round(top / scale) + scene.origin[1],
            round(right / scale) + scene.origin[0], round(bottom / scale) + scene.origin[1])
