STOP_OPTION = {"id": "stop", "label": "Stop task"}
CONTINUE_OPTION = {"id": "continue", "label": "Continue"}
APPROVE_OPTION = {"id": "approve", "label": "Approve this action"}


def ask(message, windows=None, approval=False):
    """Build the human question: pick a window, approve a risky action, or continue or stop."""
    if windows:
        options = [{"id": w["window_id"], "label": w["title"] or w["class_name"]} for w in windows]
    else:
        options = [APPROVE_OPTION, CONTINUE_OPTION] if approval else [CONTINUE_OPTION]
    return {
        "status": "awaiting_human",
        "message": message,
        "question": {"prompt": message, "options": options + [STOP_OPTION]},
    }
