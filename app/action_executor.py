import logging

from pywinauto import Desktop

from app.control_discovery import get_window_controls
from app.decision_space import build_decision_space


logger = logging.getLogger(__name__)

# Keep the initial execution surface deliberately small.
ALLOWED_ACTIONS = {
    "toggle": {"Bold (Ctrl+B)"}
}


def _log_stage(hwnd, choice_id, stage, status, request_id, run_id, step):
    logger.info(
        "action_stage_%s request_id=%s run_id=%s step=%s hwnd=%s choice_id=%s stage=%s",
        status,
        request_id or "unknown",
        run_id or "standalone",
        step,
        hwnd,
        choice_id,
        stage,
    )


def execute_action(hwnd: int, choice_id: str, request_id=None, run_id=None, step=None):
    logger.info(
        "action_started request_id=%s run_id=%s step=%s hwnd=%s choice_id=%s",
        request_id or "unknown",
        run_id or "standalone",
        step,
        hwnd,
        choice_id,
    )
    try:
        result = _execute_action(hwnd, choice_id, request_id, run_id, step)
    except Exception as error:
        logger.warning(
            "action_failed request_id=%s run_id=%s step=%s hwnd=%s "
            "choice_id=%s error_type=%s error=%s",
            request_id or "unknown",
            run_id or "standalone",
            step,
            hwnd,
            choice_id,
            type(error).__name__,
            " ".join(str(error).split()),
        )
        raise

    logger.info(
        "action_completed request_id=%s run_id=%s step=%s hwnd=%s choice_id=%s action=%s",
        request_id or "unknown",
        run_id or "standalone",
        step,
        hwnd,
        choice_id,
        result.get("action"),
    )
    return result


def _execute_action(hwnd: int, choice_id: str, request_id, run_id, step):
    # 1. Discover the current controls again.
    _log_stage(hwnd, choice_id, "control_discovery", "started", request_id, run_id, step)
    discovery = get_window_controls(hwnd)

    if discovery.get("error"):
        raise ValueError(discovery["error"])
    _log_stage(hwnd, choice_id, "control_discovery", "completed", request_id, run_id, step)

    # 2. Rebuild the decision space from the fresh snapshot.
    _log_stage(hwnd, choice_id, "decision_space", "started", request_id, run_id, step)
    decision_space = build_decision_space(discovery["controls"])
    _log_stage(hwnd, choice_id, "decision_space", "completed", request_id, run_id, step)

    _log_stage(hwnd, choice_id, "choice_revalidation", "started", request_id, run_id, step)
    selected = next(
        (choice for choice in decision_space["choices"]
         if choice["id"] == choice_id),
        None
    )

    if selected is None:
        raise ValueError("Choice is no longer available.")
    logger.info(
        "action_choice_validated request_id=%s run_id=%s step=%s hwnd=%s "
        "choice_id=%s choice_label=%r",
        request_id or "unknown",
        run_id or "standalone",
        step,
        hwnd,
        choice_id,
        selected.get("label"),
    )
    _log_stage(hwnd, choice_id, "choice_revalidation", "completed", request_id, run_id, step)

    action = selected["action"]
    control_id = selected["control_id"]
    control_name = selected.get("control_name", "")

    # 3. Enforce the execution allowlist.
    _log_stage(hwnd, choice_id, "allowlist", "started", request_id, run_id, step)
    if action not in ALLOWED_ACTIONS:
        raise ValueError(f"Action is not allowed: {action}")

    if control_name not in ALLOWED_ACTIONS[action]:
        raise ValueError(f"Control is not allowed: {control_name}")
    _log_stage(hwnd, choice_id, "allowlist", "completed", request_id, run_id, step)

    # 4. Resolve the control again from the current window.
    _log_stage(hwnd, choice_id, "control_revalidation", "started", request_id, run_id, step)
    window = Desktop(backend="uia").window(handle=hwnd)

    if not window.exists():
        raise ValueError("Target window no longer exists.")

    elements = window.descendants()

    if control_id is None or control_id >= len(elements):
        raise ValueError("Control could not be found.")

    element = elements[control_id]

    # 5. Revalidate the control immediately before execution.
    if not element.is_visible():
        raise ValueError("Control is no longer visible.")

    if not element.is_enabled():
        raise ValueError("Control is no longer enabled.")

    info = element.element_info

    if info.name != control_name:
        raise ValueError("Control identity changed. Refusing to execute.")

    if info.control_type != selected["control_type"]:
        raise ValueError("Control type changed. Refusing to execute.")

    if not hasattr(element, "iface_toggle"):
        raise ValueError("Toggle pattern is unavailable.")

    toggle_pattern = element.iface_toggle

    if toggle_pattern is None:
        raise ValueError("Toggle pattern is unavailable.")
    _log_stage(hwnd, choice_id, "control_revalidation", "completed", request_id, run_id, step)

    # 6. Execute the approved action.
    _log_stage(hwnd, choice_id, "toggle", "started", request_id, run_id, step)
    toggle_pattern.Toggle()
    _log_stage(hwnd, choice_id, "toggle", "completed", request_id, run_id, step)

    return {
        "status": "executed",
        "action": action,
        "control": control_name,
        "window": discovery["window"]
    }
