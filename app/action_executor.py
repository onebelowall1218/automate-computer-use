
from pywinauto import Desktop

from app.control_discovery import get_window_controls
from app.decision_space import build_decision_space


# Keep the initial execution surface deliberately small.
ALLOWED_ACTIONS = {
    "toggle": {"Bold (Ctrl+B)"}
}


def execute_action(hwnd: int, choice_id: str):
    # 1. Discover the current controls again.
    discovery = get_window_controls(hwnd)

    if discovery.get("error"):
        raise ValueError(discovery["error"])

    # 2. Rebuild the decision space from the fresh snapshot.
    decision_space = build_decision_space(discovery["controls"])

    selected = next(
        (choice for choice in decision_space["choices"]
         if choice["id"] == choice_id),
        None
    )

    if selected is None:
        raise ValueError("Choice is no longer available.")

    action = selected["action"]
    control_id = selected["control_id"]
    control_name = selected.get("control_name", "")

    # 3. Enforce the execution allowlist.
    if action not in ALLOWED_ACTIONS:
        raise ValueError(f"Action is not allowed: {action}")

    if control_name not in ALLOWED_ACTIONS[action]:
        raise ValueError(f"Control is not allowed: {control_name}")

    # 4. Resolve the control again from the current window.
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

    # 6. Execute the approved action.
    toggle_pattern.Toggle()

    return {
        "status": "executed",
        "action": action,
        "control": control_name,
        "window": discovery["window"]
    }
