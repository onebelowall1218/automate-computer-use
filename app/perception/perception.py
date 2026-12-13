from io import BytesIO
from time import perf_counter

from PIL import Image

from app.perception import gate, marks, vlm
from app.perception.elements import Scene, covered, shift
from app.perception.fusion import fuse

INSIDE_AREA = 0.5  # share of an element that must lie in the scanned area


class Perception:
    """Finds the UI elements on a screenshot (YOLO + OCR), and picks the one a step needs (decision model, VLM only if it must).

    Detectors and models are built on first use, so importing this costs nothing.
    """

    def __init__(self, yolo=None, ocr=None, llm=None):
        self._yolo, self._ocr, self._llm = yolo, ocr, llm
        self._last = None  # (scene, area) of the latest scan, reused while that area looks the same

    def scan(self, png=None, origin=None, uia=(), area=None) -> Scene:
        """Detect and fuse. With no png the whole desktop is captured and `origin` is its top left; boxes are desktop pixels.

        `uia` are exact controls to fuse in; `area` (desktop pixels) keeps only elements inside it and lets an unchanged area reuse the last scene.
        """
        if png is None:
            from app.screen import capture_origin, capture_png
            png, origin = capture_png(), capture_origin()
        origin = origin or (0, 0)
        if self._unchanged(png, origin, area):
            return self._last[0]
        started = perf_counter()
        image = Image.open(BytesIO(png)).convert("RGB")
        rgb = _array(image)
        timings = {"decode_s": perf_counter() - started}
        yolo_boxes = _timed(timings, "yolo_s", self.yolo.detect, rgb)
        texts = _timed(timings, "ocr_s", self._read_text, rgb)
        elements = _timed(timings, "fuse_s", fuse, _moved(yolo_boxes, origin), _moved(texts, origin), image.size, list(uia))
        if area:
            elements = [e for e in elements if covered(e.bbox, area) >= INSIDE_AREA]
        timings.update(raw_boxes=len(yolo_boxes), raw_text=len(texts))
        scene = Scene(elements, image.size, origin, png, {k: round(v, 3) if isinstance(v, float) else v for k, v in timings.items()})
        self._last = (scene, area)
        return scene

    def resolve(self, scene, instruction, history, ask, limit, run=None):
        """The element the next step should act on, or None. The decision model chooses (through `ask`, at most `limit` options);
        a VLM is asked only for a missing one."""
        base, scale = marks.model_image(scene.png)
        images = [marks.encode(base), marks.encode(marks.draw_marks(base, scene.elements, scene.origin, scale))]
        picked = gate.choose_element(ask, scene, instruction, list(history), images, limit)
        if picked == gate.NEED_VLM:
            found = vlm.find_missing(self.llm, scene, instruction, images, base.size, scale, run)
            picked = scene.add(self._inside_area(scene, found)) if found else None
        self._record_choice(scene, picked, run)
        return picked

    @property
    def yolo(self):
        if self._yolo is None:
            from app.perception.detectors import YoloDetector
            self._yolo = YoloDetector()
        return self._yolo

    @property
    def ocr(self):
        if self._ocr is None:
            from app.perception.detectors import create_ocr
            self._ocr = create_ocr()
        return self._ocr

    @property
    def llm(self):
        if self._llm is None:
            from app.models import fast_vision_llm
            self._llm = fast_vision_llm()
        return self._llm

    def _record_choice(self, scene, element, run):
        """Save the full-size scene with every box and the chosen one in green; later steps of the run show this image."""
        if run is None:
            return
        marked = marks.draw_marks(Image.open(BytesIO(scene.png)), scene.elements, scene.origin, 1.0, chosen=element)
        buffer = BytesIO()
        marked.save(buffer, format="PNG")
        run.save_screenshot(buffer.getvalue())
        with run.step("element_marked") as step:
            step.label = f"m{element.id} {element.label}".strip() if element else "no box chosen: the element is not on screen"

    def _inside_area(self, scene, element):
        """A found box cut to the scanned window area, so a loose vision answer never reaches over the taskbar or other windows."""
        area = self._last[1] if self._last and self._last[0] is scene else None
        if area:
            left, top, right, bottom = area
            box = (max(element.bbox[0], left), max(element.bbox[1], top), min(element.bbox[2], right), min(element.bbox[3], bottom))
            if box[2] > box[0] and box[3] > box[1]:
                element.bbox = box
        return element

    def _unchanged(self, png, origin, area):
        if not (area and self._last and self._last[1] == area):
            return False
        from app.screen import changed
        return not changed(self._last[0].png, png, area, origin)

    def _read_text(self, rgb):
        try:
            return self.ocr.detect(rgb)
        except Exception:
            return []


def _array(image):
    import numpy as np
    return np.asarray(image)


def _moved(elements, origin):
    for element in elements:
        element.bbox = shift(element.bbox, *origin)
    return elements


def _timed(timings, key, function, *args):
    started = perf_counter()
    result = function(*args)
    timings[key] = perf_counter() - started
    return result
