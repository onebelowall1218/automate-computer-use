
import base64
import requests
import json
import mss
import mss.tools

from app.control_discovery import get_window_controls
from app.decision_space import build_decision_space


OLLAMA_URL = "http://localhost:11434/v1/systemone"
MODEL = "d3:2b"


def capture_screen_base64():
    """Capture the primary monitor and return a Base64 PNG."""
    with mss.mss() as sct:
        monitor = sct.monitors[1]
        screenshot = sct.grab(monitor)
        image_bytes = mss.tools.to_png(
            screenshot.rgb,
            screenshot.size
        )

    return base64.b64encode(image_bytes).decode("utf-8")


def decide(hwnd: int, instruction: str, history=None):
    history = history or []
    # 1. Discover controls in the target window
    discovery = get_window_controls(hwnd)

    if discovery.get("error"):
        raise ValueError(discovery["error"])

    # 2. Generate possible decisions
    decision_space = build_decision_space(discovery["controls"])
    choices = decision_space["choices"]

    # 3. Convert choices into d3 criteria
    criteria = {
        choice["id"]: choice["label"]
        for choice in choices
    }

    # 4. Capture the screen
    screenshot = capture_screen_base64()

    # 5. Construct the d3 request
    payload = {
        "model": MODEL,
        "state": (
            f"User instruction: {instruction}\n"
            f"Target application: {discovery['window']}\n"
            f"Previous actions and observations:\n"
            f"{json.dumps(history, ensure_ascii=False)}\n"
            "Choose the most appropriate next action."
        ),
        "images": [screenshot],
        "questions": {
            "next_action": {
                "type": "choice",
                "instructions": (
                    "Choose exactly one action from the available choices. "
                    "Choose system_wait if no useful action is currently "
                    "appropriate. Choose system_human if the task is "
                    "unclear or requires human intervention."
                ),
                "criteria": criteria
            }
        }
    }

    # 6. Ask d3 to make a decision
    response = requests.post(
        OLLAMA_URL,
        json=payload,
        timeout=120
    )
    response.raise_for_status()

    # 7. Return the decision without executing anything
    return {
        "window": discovery["window"],
        "instruction": instruction,
        "total_choices": len(choices),
        "choices": choices,
        "decision": response.json()
    }
