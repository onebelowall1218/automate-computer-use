import base64
import json
import logging

import mss
import mss.tools
import requests

from app.control_discovery import get_window_controls
from app.decision_space import build_decision_space


logger = logging.getLogger(__name__)

OLLAMA_URL = "http://localhost:11434/v1/systemone"
MODEL = "d3:2b"


def capture_screen_base64(journal=None, step=None):
    """Capture the primary monitor and return a Base64 PNG."""
    with mss.mss() as sct:
        monitor = sct.monitors[1]
        screenshot = sct.grab(monitor)
        image_bytes = mss.tools.to_png(
            screenshot.rgb,
            screenshot.size
        )

    if journal is not None:
        journal.save_screenshot(step, image_bytes)

    return base64.b64encode(image_bytes).decode("utf-8")


def _stage_start(stage, run_id, step):
    logger.info(
        "decision_stage_started run_id=%s step=%s stage=%s",
        run_id,
        step,
        stage,
    )


def _stage_failed(stage, run_id, step, error):
    logger.warning(
        "decision_stage_failed run_id=%s step=%s stage=%s error_type=%s error=%s",
        run_id,
        step,
        stage,
        type(error).__name__,
        " ".join(str(error).split()),
    )


def decide(hwnd: int, instruction: str, history=None, journal=None, step=None):
    history = history or []
    run_id = journal.run_id if journal else "standalone"

    # 1. Discover controls in the target window
    _stage_start("control_discovery", run_id, step)
    try:
        discovery = get_window_controls(hwnd)
    except Exception as error:
        _stage_failed("control_discovery", run_id, step, error)
        raise
    if discovery.get("error"):
        error = ValueError(discovery["error"])
        _stage_failed("control_discovery", run_id, step, error)
        raise error
    logger.info(
        "decision_stage_completed run_id=%s step=%s stage=control_discovery controls=%s",
        run_id,
        step,
        discovery.get("total_discovered", 0),
    )

    # 2. Generate possible decisions
    _stage_start("decision_space", run_id, step)
    try:
        decision_space = build_decision_space(discovery["controls"])
    except Exception as error:
        _stage_failed("decision_space", run_id, step, error)
        raise
    choices = decision_space["choices"]
    logger.info(
        "decision_stage_completed run_id=%s step=%s stage=decision_space choices=%s",
        run_id,
        step,
        len(choices),
    )

    # 3. Convert choices into d3 criteria
    criteria = {
        choice["id"]: choice["label"]
        for choice in choices
    }

    # 4. Capture the screen
    _stage_start("screenshot_capture", run_id, step)
    try:
        screenshot = capture_screen_base64(journal=journal, step=step)
    except Exception as error:
        _stage_failed("screenshot_capture", run_id, step, error)
        raise
    logger.info(
        "decision_stage_completed run_id=%s step=%s stage=screenshot_capture",
        run_id,
        step,
    )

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
    _stage_start("model_request", run_id, step)
    try:
        response = requests.post(
            OLLAMA_URL,
            json=payload,
            timeout=120
        )
        response.raise_for_status()
        decision = response.json()
    except Exception as error:
        _stage_failed("model_request", run_id, step, error)
        raise
    logger.info(
        "decision_stage_completed run_id=%s step=%s stage=model_request",
        run_id,
        step,
    )

    # 7. Return the decision without executing anything
    return {
        "window": discovery["window"],
        "instruction": instruction,
        "total_choices": len(choices),
        "choices": choices,
        "decision": decision
    }
