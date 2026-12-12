from dataclasses import dataclass, field
from difflib import SequenceMatcher

MIN_NAME_SCORE = 0.6
AMBIGUITY_GAP = 0.1


@dataclass(frozen=True)
class Selector:
    """Describes a control by what it is, not by where it sits in the tree."""

    name: str | None = None
    control_type: str | None = None
    automation_id: str | None = None
    ordinal: int | None = None  # 1-based, by on-screen position (top, then left)


@dataclass
class Match:
    control: object = None
    candidates: list = field(default_factory=list)
    ambiguous: bool = False


def resolve(snapshot, selector, pattern=None):
    """Find the best control for a selector; flag it when another one fits almost as well.

    With a pattern, only controls that support it are considered, so a label nested
    inside a button does not make the button look ambiguous.
    """
    controls = [c for c in snapshot.controls if pattern is None or pattern in c.patterns]
    scored = [(_score(control, selector), control) for control in controls]
    scored = [(score, control) for score, control in scored if score >= MIN_NAME_SCORE]
    if not scored:
        return Match()

    if selector.ordinal is not None:
        best = max(score for score, _ in scored)  # count only controls that look like the named one
        scored = [(score, control) for score, control in scored if score == best]
        ordered = sorted((c for _, c in scored), key=_position)
        index = selector.ordinal - 1
        chosen = ordered[index] if 0 <= index < len(ordered) else None
        return Match(control=chosen, candidates=ordered)

    scored.sort(key=lambda item: (-item[0], _position(item[1])))
    candidates = [control for _, control in scored]
    ambiguous = len(scored) > 1 and scored[0][0] - scored[1][0] < AMBIGUITY_GAP
    return Match(control=scored[0][1], candidates=candidates, ambiguous=ambiguous)


def _score(control, selector):
    if selector.control_type and control.control_type.lower() != selector.control_type.lower():
        return 0.0
    if selector.automation_id and control.automation_id != selector.automation_id:
        return 0.0
    if not selector.name:
        return 1.0

    wanted, actual = selector.name.lower(), control.name.lower()
    if wanted == actual:
        return 1.0 if selector.name == control.name else 0.95
    if wanted in actual:
        return 0.8
    return SequenceMatcher(None, wanted, actual).ratio()


def _position(control):
    left, top, _, _ = control.rectangle
    return (top, left)
