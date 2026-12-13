import hashlib
import logging
from pathlib import Path

from app.models.errors import ModelError
from app.perception.detectors.base import Detector
from app.perception.elements import Element, covered, area

logger = logging.getLogger(__name__)

WEIGHTS_DIR = Path(__file__).resolve().parents[1] / "weights"
REPO = "swaynehales/uitag-yolo11s-ui-detect-v1"
CHECKPOINT = "uitag-yolo11s-ui-detect-v1.pt"
CHECKPOINT_URL = f"https://huggingface.co/{REPO}/resolve/main/{CHECKPOINT}"
CHECKPOINT_SHA256 = "a1b6237dd636592a560b30d569170978babad6bb4b88a5f4d1b3b5ac40a06ccb"
EDGE = 2  # px: a box this close to a tile border was cut by it
CLIPPED_COVER = 0.8  # a cut box mostly inside another box is a fragment of it


def tile_origins(length, tile, overlap):
    """Start offsets along one axis; the last tile is shifted inward so every tile is full size."""
    if length <= tile:
        return [0]
    starts = list(range(0, length - tile + 1, max(1, int(tile * (1 - overlap)))))
    if starts[-1] + tile < length:
        starts.append(length - tile)
    return starts


def ensure_weights(path=None):
    """The checkpoint path, downloading and verifying it on first use."""
    import urllib.request
    path = Path(path) if path else WEIGHTS_DIR / CHECKPOINT
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    logger.info("downloading %s", CHECKPOINT_URL)
    with urllib.request.urlopen(CHECKPOINT_URL, timeout=120) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != CHECKPOINT_SHA256:
        raise ModelError(f"checkpoint from {CHECKPOINT_URL} does not match its published SHA-256")
    path.write_bytes(data)
    return path


class YoloDetector(Detector):
    """Tiled YOLO UI-element detector (GroundCUA classes). FP32 only: FP16 returned no detections on the test GPU."""

    def __init__(self, weights=None, conf=0.3, tile=640, overlap=0.2, nms_iou=0.5, device=None):
        import torch
        from ultralytics import YOLO
        self.conf, self.tile, self.overlap, self.nms_iou = conf, tile, overlap, nms_iou
        self.device = device or ("cuda:0" if torch.cuda.is_available() else "cpu")
        self.model = YOLO(str(ensure_weights(weights)))
        self.model.to(self.device)
        self.names = {int(k): v for k, v in self.model.names.items()}

    def detect(self, rgb):
        import numpy as np
        height, width = rgb.shape[:2]
        origins = [(x, y) for y in tile_origins(height, self.tile, self.overlap) for x in tile_origins(width, self.tile, self.overlap)]
        tiles = [np.ascontiguousarray(rgb[y:y + self.tile, x:x + self.tile][:, :, ::-1]) for x, y in origins]
        results = self.model.predict(tiles, imgsz=self.tile, conf=self.conf, device=self.device, verbose=False, batch=len(tiles))
        found = [self._tile_boxes(result, x, y, width, height) for (x, y), result in zip(origins, results)]
        boxes = [item for part in found for item in part]
        return self._merge(boxes)

    def _tile_boxes(self, result, ox, oy, width, height):
        """(box in image pixels, class id, confidence, cut by a tile border) for each detection in one tile."""
        out = []
        for box, cls, conf in zip(result.boxes.xyxy.cpu().numpy(), result.boxes.cls.cpu().numpy(), result.boxes.conf.cpu().numpy()):
            x1, y1, x2, y2 = box[0] + ox, box[1] + oy, box[2] + ox, box[3] + oy
            cut = ((ox > 0 and box[0] <= EDGE) or (ox + self.tile < width and box[2] >= self.tile - EDGE)
                   or (oy > 0 and box[1] <= EDGE) or (oy + self.tile < height and box[3] >= self.tile - EDGE))
            out.append(((max(0, round(x1)), max(0, round(y1)), min(width, round(x2)), min(height, round(y2))), int(cls), float(conf), cut))
        return out

    def _merge(self, boxes):
        """Class-aware NMS across tiles, then drop fragments of elements that a tile border cut in two."""
        if not boxes:
            return []
        import torch
        from torchvision.ops import batched_nms
        coords = torch.tensor([b[0] for b in boxes], dtype=torch.float32)
        keep = batched_nms(coords, torch.tensor([b[2] for b in boxes]), torch.tensor([b[1] for b in boxes]), self.nms_iou).tolist()
        kept = [boxes[i] for i in keep]
        def fragment(b):
            return b[3] and any(o is not b and area(o[0]) > area(b[0]) and covered(b[0], o[0]) >= CLIPPED_COVER for o in kept)

        whole = [b for b in kept if not fragment(b)]
        return [Element(self.names[cls], "", box, conf, "yolo") for box, cls, conf, _ in whole]
