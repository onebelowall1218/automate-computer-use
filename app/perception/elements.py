from dataclasses import dataclass, field

TEXT = "text"
NON_INTERACTIVE = {TEXT, "Information_Display"}


@dataclass
class Element:
    """One thing found on screen. bbox is (left, top, right, bottom) in desktop screen pixels."""

    kind: str
    label: str
    bbox: tuple
    confidence: float
    source: str  # yolo | ocr | yolo+ocr | vlm
    id: int = 0

    @property
    def center(self):
        return (self.bbox[0] + self.bbox[2]) // 2, (self.bbox[1] + self.bbox[3]) // 2

    @property
    def interactive(self):
        return self.kind not in NON_INTERACTIVE

    def to_dict(self):
        return {"id": self.id, "kind": self.kind, "label": self.label, "confidence": round(self.confidence, 3),
                "bbox": list(self.bbox), "center": list(self.center), "source": self.source}


@dataclass
class Scene:
    """Everything found in one screenshot. `origin` is where the image sits on the desktop."""

    elements: list
    size: tuple  # image width, height
    origin: tuple = (0, 0)
    png: bytes = field(default=b"", repr=False)
    timings: dict = field(default_factory=dict)

    def get(self, element_id):
        return next((e for e in self.elements if e.id == element_id), None)

    def add(self, element):
        """Append an element with the next free id; existing ids never change."""
        element.id = max((e.id for e in self.elements), default=0) + 1
        self.elements.append(element)
        return element

    def to_dict(self):
        return {"size": list(self.size), "origin": list(self.origin), "timings": self.timings,
                "elements": [e.to_dict() for e in self.elements]}


def area(box):
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def intersection(a, b):
    return area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def covered(inner, outer):
    """Share of `inner` that lies inside `outer`."""
    return intersection(inner, outer) / area(inner) if area(inner) else 0.0


def clip(box, width, height):
    return (max(0, min(box[0], width)), max(0, min(box[1], height)), max(0, min(box[2], width)), max(0, min(box[3], height)))


def shift(box, dx, dy):
    return (box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy)
