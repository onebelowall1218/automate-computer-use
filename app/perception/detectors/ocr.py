import logging
import os
from abc import abstractmethod
from pathlib import Path

from app.models.errors import ModelError
from app.perception.detectors.base import Detector
from app.perception.elements import TEXT, Element

logger = logging.getLogger(__name__)

MIN_SCORE = 0.5
PHRASE_GAP = 0.6  # a gap wider than this share of the text height splits a line (separate buttons, columns)
DEFAULT_ENGINES = "rapid,paddle"  # PaddleOCR is more accurate but needs ~30 s per 1080p image on CPU (measured), so it is second
OCR_CACHE = Path(__file__).resolve().parents[1] / "weights" / "ocr"


class Ocr(Detector):
    """Reads text lines from a BGR-agnostic RGB image; each line is a `text` element."""

    def detect(self, rgb):
        return [Element(TEXT, text, box, float(score), "ocr") for text, box, score in self.read(rgb[:, :, ::-1]) if text.strip() and score >= MIN_SCORE]

    @abstractmethod
    def read(self, bgr):
        """(text, (left, top, right, bottom), score) per text line."""


class RapidOcr(Ocr):
    """RapidOCR on ONNX Runtime: small, fast on CPU."""

    def __init__(self):
        from rapidocr import RapidOCR
        self.engine = RapidOCR(params={"Global.log_level": "warning"})

    def read(self, bgr):
        result = self.engine(bgr, return_word_box=True)
        if result.txts is None:
            return []
        lines = []
        for text, quad, score, words in zip(result.txts, result.boxes, result.scores, result.word_results):
            lines += _phrases(words) if words else [(text, _bounds(quad), score)]
        return lines


class PaddleOcr(Ocr):
    """PaddleOCR (PP-OCRv5 mobile models) on CPU, with oneDNN off because Paddle 3.3's oneDNN path crashes on Windows."""

    def __init__(self):
        os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(OCR_CACHE))
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        from paddleocr import PaddleOCR
        self.engine = PaddleOCR(text_detection_model_name="PP-OCRv5_mobile_det", text_recognition_model_name="PP-OCRv5_mobile_rec",
                                use_doc_orientation_classify=False, use_doc_unwarping=False, use_textline_orientation=False,
                                device="cpu", enable_mkldnn=False)

    def read(self, bgr):
        page = self.engine.predict(bgr)[0]
        return [(text, tuple(int(v) for v in box), score) for text, box, score in zip(page["rec_texts"], page["rec_boxes"], page["rec_scores"])]


class FallbackOcr(Detector):
    """Tries OCR engines in order; an engine is built on first use, and the next one answers when it fails."""

    def __init__(self, factories):
        self.factories, self.engines = list(factories), {}

    def detect(self, rgb):
        errors = []
        for index, factory in enumerate(self.factories):
            try:
                engine = self.engines.get(index) or self.engines.setdefault(index, factory())
                return engine.detect(rgb)
            except Exception as error:
                errors.append(f"{factory.__name__}: {error}")
                logger.warning("ocr_fallback failed=%s error=%s", factory.__name__, " ".join(str(error).split())[:300])
        raise ModelError("no OCR engine could read the screen: " + " | ".join(errors))


OCRS = {"rapid": RapidOcr, "paddle": PaddleOcr}


def create_ocr(spec=None):
    """'rapid,paddle' -> engines in order. Default comes from OCR_ENGINES in the environment."""
    names = [name.strip() for name in (spec or os.environ.get("OCR_ENGINES", DEFAULT_ENGINES)).split(",") if name.strip()]
    return FallbackOcr(OCRS[name] for name in names)


def _bounds(quad):
    xs, ys = [p[0] for p in quad], [p[1] for p in quad]
    return int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))


def _phrases(words):
    """Split one line's (text, score, quad) words into phrases wherever the gap is wider than a word space."""
    phrases = [[]]
    for text, score, quad in words:
        box = _bounds(quad)
        if phrases[-1] and box[0] - phrases[-1][-1][1][2] > PHRASE_GAP * (box[3] - box[1]):
            phrases.append([])
        phrases[-1].append((text, box, score))
    return [(" ".join(w[0] for w in p), (min(w[1][0] for w in p), min(w[1][1] for w in p), max(w[1][2] for w in p), max(w[1][3] for w in p)),
             min(w[2] for w in p)) for p in phrases]
