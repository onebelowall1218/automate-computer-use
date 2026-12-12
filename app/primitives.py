from dataclasses import dataclass
import os
import subprocess
import time

from app.actuators import PatternActuator
from app.observation import EXPAND_STATES, TOGGLE_STATES, diff, observe
from app.policy import needs_human
from app.selectors import resolve
from app.windows import get_open_windows

SETTLE_SECONDS = 1.5
FIND_SECONDS = 1.5
POLL_SECONDS = 0.1
READ_CHARS = 5000
SCROLL_AMOUNTS = {"up": 0, "down": 3}  # UIA ScrollAmount: LargeDecrement, LargeIncrement
NO_SCROLL = 2


@dataclass
class Outcome:
    status: str  # ok | failed | uncertain | blocked
    evidence: str = ""
    value: object = None
    observe_ms: float = 0.0

    @property
    def ok(self):
        return self.status == "ok"


@dataclass
class Context:
    hwnd: int
    control: object
    before: object
    params: dict
    result: object = None


@dataclass
class Primitive:
    name: str
    pattern: str | None
    perform: callable
    verify: callable


def run_primitive(name, hwnd, selector, approved=False, snapshot=None, actuator=None, **params):
    """Resolve the target, check preconditions, act (through the actuator), then verify the effect."""
    primitive = PRIMITIVES[name]
    actuator = actuator or PatternActuator()
    before, checked = _find_target(primitive, hwnd, selector, approved, snapshot)
    if isinstance(checked, Outcome):
        checked.observe_ms = before.taken_ms
        return checked

    context = Context(hwnd, checked, before, params)
    try:
        context.result = actuator.perform(primitive, context)
        result = primitive.verify(context)
    except Exception as error:
        result = Outcome("failed", f"{type(error).__name__}: {error}")
    result.observe_ms = before.taken_ms
    return result


def launch(command, expect_title, timeout=15):
    """Start a program or open a path or URL, and wait for its window to appear."""
    known = {window["window_id"] for window in get_open_windows()}
    if isinstance(command, str):
        os.startfile(command)
    else:
        subprocess.Popen(command)

    def appeared():
        return next(
            (w for w in get_open_windows()
             if w["window_id"] not in known and expect_title.lower() in w["title"].lower()),
            None,
        )

    window = wait_for(appeared, timeout)
    if window is None:
        return Outcome("failed", f'no new window titled "{expect_title}" within {timeout}s')
    return Outcome("ok", f'window "{window["title"]}" appeared', value=window)


def wait_for(condition, timeout=5.0, interval=0.2):
    """Poll until the condition returns something truthy; return it, or None on timeout."""
    deadline = time.monotonic() + timeout
    while True:
        result = condition()
        if result or time.monotonic() >= deadline:
            return result or None
        time.sleep(interval)


def _find_target(primitive, hwnd, selector, approved, snapshot=None):
    """Observe until the target shows up (menus and pages load late); return (snapshot, control or Outcome)."""
    deadline = time.monotonic() + FIND_SECONDS
    while True:
        snapshot = snapshot or observe(hwnd, include_static=primitive.name == "read",
                                       clickable=primitive.pattern is None and primitive.name != "read")
        checked = _check_preconditions(primitive, snapshot, selector, approved)
        missing = isinstance(checked, Outcome) and checked.evidence.startswith("target not found")
        if not missing or time.monotonic() >= deadline:
            return snapshot, checked
        snapshot = None
        time.sleep(POLL_SECONDS)


def _check_preconditions(primitive, snapshot, selector, approved):
    """Return the chosen Control, or an Outcome describing why the action cannot run."""
    match = resolve(snapshot, selector, primitive.pattern)
    control = match.control
    if control is None:
        return Outcome("failed", f"target not found: {selector}")
    if match.ambiguous:
        names = ", ".join(f'{c.ref} "{c.name or c.automation_id}"' for c in match.candidates[:4])
        return Outcome("failed", f"ambiguous target, candidates: {names}")
    if not control.enabled:
        return Outcome("failed", f'"{control.name}" is disabled')

    reason = None if approved else needs_human(primitive.name, control)
    if reason:
        return Outcome("blocked", reason)
    return control


def _settled(check):
    """Re-run a check until it passes or the settle time runs out."""
    return wait_for(lambda: check() or None, SETTLE_SECONDS, POLL_SECONDS)


def _toggle_state(element):
    return TOGGLE_STATES.get(element.iface_toggle.CurrentToggleState)


def _expand_state(element):
    return EXPAND_STATES.get(element.iface_expand_collapse.CurrentExpandCollapseState)


def _set_toggle(element, on):
    if _toggle_state(element) != ("on" if on else "off"):
        element.iface_toggle.Toggle()


def _verify_toggle(context):
    wanted = "on" if context.params["on"] else "off"
    reached = _settled(lambda: _toggle_state(context.control.element) == wanted)
    return Outcome("ok" if reached else "failed", f"toggle={_toggle_state(context.control.element)}")


def _verify_invoke(context):
    """Invoking has no state to read back, so judge it by what changed around it."""
    def changed():
        try:
            return not diff(context.before, observe(context.hwnd)).empty
        except Exception:
            return True  # the window itself went away, which is a change

    return (Outcome("ok", "the window changed")
            if _settled(changed) else Outcome("uncertain", "no visible change after invoke"))


def _verify_state(read, wanted):
    def verify(context):
        reached = _settled(lambda: read(context.control.element) == wanted)
        return Outcome("ok" if reached else "failed", f"state={read(context.control.element)}")
    return verify


def _selected(element):
    return element.iface_selection_item.CurrentIsSelected


def _read_text(element):
    try:
        return element.iface_value.CurrentValue
    except Exception:
        pass
    try:
        return element.iface_text.DocumentRange.GetText(READ_CHARS)
    except Exception:
        return element.element_info.name


def _verify_set_value(context):
    wanted = context.params["text"]
    reached = _settled(lambda: context.control.element.iface_value.CurrentValue == wanted)
    return Outcome("ok" if reached else "failed", f'value={context.control.element.iface_value.CurrentValue!r}')


def _scroll_percent(element):
    return element.iface_scroll.CurrentVerticalScrollPercent


def _scroll(element, direction):
    amount = SCROLL_AMOUNTS[direction]
    before = _scroll_percent(element)
    element.iface_scroll.Scroll(NO_SCROLL, amount)
    return before


def _verify_scroll(context):
    now = context.control.element.iface_scroll.CurrentVerticalScrollPercent
    moved = _settled(lambda: context.control.element.iface_scroll.CurrentVerticalScrollPercent != context.result)
    return Outcome("ok" if moved else "uncertain", f"scroll {context.result:.0f}% -> {now:.0f}%")


PRIMITIVES = {p.name: p for p in [
    Primitive("set_toggle", "toggle", _set_toggle, _verify_toggle),
    Primitive("invoke", "invoke", lambda element: element.iface_invoke.Invoke(), _verify_invoke),
    Primitive("select", "selection_item", lambda element: element.iface_selection_item.Select(),
              _verify_state(_selected, True)),
    Primitive("expand", "expand_collapse", lambda element: element.iface_expand_collapse.Expand(),
              _verify_state(_expand_state, "expanded")),
    Primitive("collapse", "expand_collapse", lambda element: element.iface_expand_collapse.Collapse(),
              _verify_state(_expand_state, "collapsed")),
    Primitive("set_value", "value", lambda element, text: element.iface_value.SetValue(text),
              _verify_set_value),
    Primitive("read", None, _read_text, lambda context: Outcome("ok", "read", value=context.result)),
    Primitive("scroll", "scroll", _scroll, _verify_scroll),
    Primitive("click", None, None, _verify_invoke),  # pointer only: controls that expose no pattern
    Primitive("submit", None, None, _verify_invoke),  # pointer only: click the field, press Enter
]}
