import logging

from app.decision_space import build_action_choices
from app.observation import observe, snapshot_controls
from app.primitives import run_primitive
from app.selectors import Selector
from app.windows import resolve_window_id

logger = logging.getLogger(__name__)

# Choice action -> (primitive, fixed parameters)
ACTIONS = {
    "invoke": ("invoke", {}),
    "turn_on": ("set_toggle", {"on": True}),
    "turn_off": ("set_toggle", {"on": False}),
    "expand": ("expand", {}),
    "collapse": ("collapse", {}),
    "select": ("select", {}),
    "read": ("read", {}),
    "type": ("set_value", {}),
    "click": ("click", {}),
    "submit": ("submit", {}),
    "scroll_down": ("scroll", {"direction": "down"}),
    "scroll_up": ("scroll", {"direction": "up"}),
}
IDENTITY_FIELDS = ("title", "class_name", "process_id")
IDENTITY_CHANGED = "Target window identity changed. Refusing to execute."


class WindowNotFoundError(ValueError):
    pass


class StaleExecutionError(ValueError):
    pass


class NeedsApprovalError(ValueError):
    pass


def execute_action(window_id: str, choice_id: str, expected_window=None, approved=False, text=None, actuator=None):
    """Revalidate the choice against the live window, then run it as a verified primitive."""
    try:
        window = _resolve_window(window_id, expected_window)
        snapshot = observe(window["handle"], clickable=True)
        choice = _find_choice(snapshot, window, choice_id)
        primitive, params = ACTIONS[choice["action"]]
        if choice["requires_input"]:
            if text is None:
                raise ValueError("This action needs text to type.")
            params = {**params, "text": text}
        selector = Selector(
            name=choice["control_name"] or None,
            control_type=choice["control_type"],
            automation_id=choice["automation_id"] or None,
            ordinal=choice.get("occurrence"),
        )
        outcome = run_primitive(primitive, window["handle"], selector, approved=approved,
                                snapshot=snapshot, actuator=actuator, **params)
        if outcome.status == "blocked":
            raise NeedsApprovalError(outcome.evidence)
        if outcome.status == "failed":
            raise ValueError(outcome.evidence)
    except Exception as error:
        logger.warning(
            "action_failed window_id=%s choice_id=%s error_type=%s error=%s",
            window_id, choice_id, type(error).__name__, " ".join(str(error).split()),
        )
        raise

    logger.info("action_executed window_id=%s choice_id=%s status=%s", window_id, choice_id, outcome.status)
    return {
        "status": outcome.status,
        "action": choice["action"],
        "control": choice["control_name"],
        "window": window["title"],
        "window_id": window_id,
        "evidence": outcome.evidence,
        "value": outcome.value,
    }


def _resolve_window(window_id, expected_window):
    window = resolve_window_id(window_id)
    if window is None:
        raise WindowNotFoundError("Target window is no longer available.")
    if expected_window and any(expected_window.get(f) != window.get(f) for f in IDENTITY_FIELDS):
        raise StaleExecutionError(IDENTITY_CHANGED)
    return window


def _find_choice(snapshot, window, choice_id):
    choices = build_action_choices(snapshot_controls(snapshot), window["window_id"], window["title"])
    choice = next((c for c in choices if c["id"] == choice_id), None)
    if choice is None:
        raise StaleExecutionError("Choice is no longer available.")
    return choice
