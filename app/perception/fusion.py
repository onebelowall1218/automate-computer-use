from app.perception.elements import TEXT, Element, area, covered

MIN_CONFIDENCE = 0.3
MAX_AREA_SHARE = 0.1  # a box bigger than this share of the screen is a region, not a control
DUPLICATE_COVER = 0.9  # same-kind boxes this far inside another are duplicates
TEXT_INSIDE = 0.5  # share of a text line that must lie inside a box to label it
UIA_COVER = 0.6  # a YOLO box this far inside a UI Automation control is the same thing
ROW_BAND = 10  # px: elements this close in height read as one row


def fuse(detections, texts, size, uia=()):
    """YOLO boxes + OCR lines (+ exact UI Automation controls) -> a clean, numbered list in reading order.

    Text gives YOLO boxes real labels; text no box claims stays as a `text` element.
    A UI Automation control replaces the YOLO box on the same spot, and keeps its own name.
    """
    exact = _plausible(list(uia), size)
    boxes = [b for b in _without_duplicates(_plausible(detections, size)) if not any(covered(b.bbox, u.bbox) >= UIA_COVER for u in exact)]
    owners, claimed = boxes + exact, set()
    for number, line in enumerate(texts):
        owner = _smallest_owner(line, owners)
        if owner is not None:
            if owner.source != "uia":
                owner.label = f"{owner.label} {line.label}".strip() if owner.label else line.label
                owner.source = "yolo+ocr"
            claimed.add(number)
    fused = owners + [line for number, line in enumerate(texts) if number not in claimed]
    fused.sort(key=lambda e: (e.bbox[1] // ROW_BAND, e.bbox[0]))
    for number, element in enumerate(fused, 1):
        element.id = number
    return fused


def _plausible(detections, size):
    limit = size[0] * size[1] * MAX_AREA_SHARE
    return [e for e in detections if e.confidence >= MIN_CONFIDENCE and 0 < area(e.bbox) <= limit]


def _without_duplicates(elements):
    """Drop a same-kind box that sits almost entirely inside a better or larger one."""
    ranked = sorted(elements, key=lambda e: (-e.confidence, -area(e.bbox)))
    kept = []
    for element in ranked:
        if not any(o.kind == element.kind and covered(element.bbox, o.bbox) >= DUPLICATE_COVER for o in kept):
            kept.append(element)
    return kept


def _smallest_owner(line, boxes):
    """The smallest box that holds most of a text line, or None."""
    owners = [b for b in boxes if covered(line.bbox, b.bbox) >= TEXT_INSIDE and b.kind != TEXT]
    return min(owners, key=lambda b: area(b.bbox), default=None)
