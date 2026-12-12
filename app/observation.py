from dataclasses import dataclass, field
from time import perf_counter

from pywinauto import Desktop

ACTION_PATTERNS = ("invoke", "toggle", "selection_item", "expand_collapse", "value", "text", "scroll")
STATIC_TYPES = {"Text", "Edit", "Document"}
CLICKABLE_TYPES = {"Button", "ListItem", "MenuItem", "TabItem", "Hyperlink", "CheckBox", "RadioButton", "ComboBox", "Edit", "SplitButton"}
MAX_CONTROLS = 150
MAX_VALUE_CHARS = 200
TOGGLE_STATES = {0: "off", 1: "on", 2: "mixed"}
EXPAND_STATES = {0: "collapsed", 1: "expanded", 2: "partial", 3: "leaf"}


@dataclass
class Control:
    ref: str
    control_type: str
    name: str
    automation_id: str
    enabled: bool
    patterns: frozenset
    rectangle: tuple  # left, top, right, bottom
    value: str | None = None
    state: str | None = None
    element: object = field(default=None, repr=False, compare=False)

    @property
    def key(self):
        return (self.control_type, self.name, self.automation_id)


@dataclass
class Snapshot:
    title: str = ""
    controls: list = field(default_factory=list)
    truncated: int = 0
    taken_ms: float = 0.0


@dataclass
class Diff:
    added: list = field(default_factory=list)
    removed: list = field(default_factory=list)
    changed: list = field(default_factory=list)
    title: tuple | None = None

    @property
    def empty(self):
        return not (self.added or self.removed or self.changed or self.title)


def observe(hwnd, include_static=False, max_controls=MAX_CONTROLS, clickable=False):
    """Snapshot the actionable controls of one window; `clickable` also keeps pattern-less buttons, links and the like."""
    started = perf_counter()
    window = Desktop(backend="uia").window(handle=hwnd)
    snapshot = build_snapshot(window.descendants(), include_static, max_controls, clickable)
    snapshot.title = window.window_text()
    snapshot.taken_ms = (perf_counter() - started) * 1000
    return snapshot


def build_snapshot(elements, include_static=False, max_controls=MAX_CONTROLS, clickable=False):
    snapshot = Snapshot()
    for position, element in enumerate(elements):
        control = _describe(element, include_static, clickable)
        if control is None:
            continue
        if len(snapshot.controls) >= max_controls:
            snapshot.truncated = len(elements) - position
            break
        control.ref = f"c{len(snapshot.controls) + 1}"
        snapshot.controls.append(control)
    return snapshot


def trim(snapshot, keywords, limit):
    """Keep at most `limit` controls, preferring ones whose name mentions a keyword."""
    if len(snapshot.controls) <= limit:
        return snapshot
    words = [word.lower() for word in keywords]

    def mentioned(control):
        text = f"{control.name} {control.automation_id}".lower()
        return any(word in text for word in words) or control.control_type in {"Edit", "Document"}

    wanted = [c for c in snapshot.controls if mentioned(c)][:limit]
    chosen = {id(c) for c in wanted}
    for control in snapshot.controls:
        if len(chosen) >= limit:
            break
        chosen.add(id(control))
    kept = [c for c in snapshot.controls if id(c) in chosen]
    return Snapshot(snapshot.title, kept, snapshot.truncated + len(snapshot.controls) - len(kept), snapshot.taken_ms)


def snapshot_controls(snapshot):
    """Controls as plain dicts, the shape the decision space is built from."""
    return [
        {
            "id": index, "name": control.name, "control_type": control.control_type,
            "automation_id": control.automation_id, "visible": True, "enabled": control.enabled,
            "supported_patterns": {name: True for name in control.patterns},
            "rectangle": dict(zip(("left", "top", "right", "bottom"), control.rectangle)),
        }
        for index, control in enumerate(snapshot.controls)
    ]


def render(snapshot, refs=True):
    """Compact text form of a snapshot, one control per line."""
    lines = [f'window "{snapshot.title}"']
    lines += [f"{control.ref + ' ' if refs else ''}{_describe_text(control)}" for control in snapshot.controls]
    if snapshot.truncated:
        lines.append(f"... {snapshot.truncated} more elements not examined")
    return "\n".join(lines)


def diff(before, after):
    old, new = _by_key(before), _by_key(after)
    result = Diff()
    if before.title != after.title:
        result.title = (before.title, after.title)
    result.added = [_describe_text(new[key]) for key in new.keys() - old.keys()]
    result.removed = [_describe_text(old[key]) for key in old.keys() - new.keys()]
    for key in old.keys() & new.keys():
        was, now = old[key], new[key]
        if (was.state, was.value, was.enabled) != (now.state, now.value, now.enabled):
            result.changed.append(f"{_describe_text(was)} -> {_describe_text(now)}")
    return result


def _by_key(snapshot):
    """Index controls by type, name, id and occurrence number, so duplicates stay distinct."""
    seen, indexed = {}, {}
    for control in snapshot.controls:
        seen[control.key] = seen.get(control.key, 0) + 1
        indexed[(*control.key, seen[control.key])] = control
    return indexed


def _describe_text(control):
    parts = [control.control_type, f'"{control.name}"' if control.name else f"#{control.automation_id}"]
    if control.state:
        parts.append(control.state)
    if control.value:
        parts.append(f'value="{control.value[:40]}"')
    if not control.enabled:
        parts.append("disabled")
    return " ".join(parts)


def _describe(element, include_static, clickable=False):
    """Return a Control, or None when the element is not worth showing."""
    try:
        info = element.element_info
        name, automation_id = info.name or "", info.automation_id or ""
        if not (name or automation_id) or not element.is_visible():
            return None
        rect = info.rectangle
        if rect.right <= rect.left or rect.bottom <= rect.top:
            return None

        patterns = _patterns(element)
        keep = (include_static and info.control_type in STATIC_TYPES) or (clickable and info.control_type in CLICKABLE_TYPES)
        if not patterns and not keep:
            return None
        value, state = _read_state(element, patterns)
        return Control(
            ref="", control_type=info.control_type, name=name, automation_id=automation_id,
            enabled=element.is_enabled(), patterns=patterns,
            rectangle=(rect.left, rect.top, rect.right, rect.bottom),
            value=value, state=state, element=element,
        )
    except Exception:
        return None


def _patterns(element):
    found = set()
    for name in ACTION_PATTERNS:
        try:
            if getattr(element, f"iface_{name}") is not None:
                found.add(name)
        except Exception:
            continue
    return frozenset(found)


def _read_state(element, patterns):
    state, value = [], None
    try:
        if "toggle" in patterns:
            state.append(f"toggle={TOGGLE_STATES.get(element.iface_toggle.CurrentToggleState, '?')}")
        if "selection_item" in patterns and element.iface_selection_item.CurrentIsSelected:
            state.append("selected")
        if "expand_collapse" in patterns:
            state.append(EXPAND_STATES.get(element.iface_expand_collapse.CurrentExpandCollapseState, "?"))
        if "value" in patterns:
            value = (element.iface_value.CurrentValue or "")[:MAX_VALUE_CHARS] or None
    except Exception:
        pass
    return value, " ".join(state) or None
