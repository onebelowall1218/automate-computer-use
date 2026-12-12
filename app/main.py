import logging
import uuid
from time import perf_counter

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
import mss
import mss.tools
import requests

from app.action_executor import execute_action
from app.agent import run_agent
from app.control_discovery import (
    get_active_window_controls,
    get_open_windows,
    get_window_controls,
)
from app.decision_engine import decide
from app.decision_space import build_decision_space
from app.logging_config import configure_logging
from app.run_journal import RunJournal


configure_logging()
logger = logging.getLogger(__name__)
app = FastAPI(title="Desktop Controller")


@app.middleware("http")
async def log_request(request: Request, call_next):
    request_id = uuid.uuid4().hex
    request.state.request_id = request_id
    started = perf_counter()
    status_code = 500
    error = None

    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    except Exception as exception:
        error = exception
        raise
    finally:
        duration_ms = (perf_counter() - started) * 1000
        if error is None:
            logger.info(
                "request_completed request_id=%s method=%s path=%s status=%s duration_ms=%.1f",
                request_id,
                request.method,
                request.url.path,
                status_code,
                duration_ms,
            )
        else:
            logger.error(
                "request_failed request_id=%s method=%s path=%s status=%s "
                "duration_ms=%.1f error_type=%s error=%s",
                request_id,
                request.method,
                request.url.path,
                status_code,
                duration_ms,
                type(error).__name__,
                " ".join(str(error).split()),
            )


@app.get("/health")
def health():
    return {"status": "running"}


@app.get("/screen")
def capture_screen():
    try:
        with mss.mss() as sct:
            monitor = sct.monitors[1]
            screenshot = sct.grab(monitor)
            image = mss.tools.to_png(screenshot.rgb, screenshot.size)
            return Response(content=image, media_type="image/png")
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))


@app.get("/controls")
def get_controls():
    return get_active_window_controls()


@app.get("/windows")
def list_windows():
    return {"windows": get_open_windows()}


@app.get("/windows/{hwnd}/controls")
def capture_window_controls(hwnd: int):
    return get_window_controls(hwnd)


@app.get("/windows/{hwnd}/decision-space")
def get_decision_space(hwnd: int, request: Request):
    request_id = request.state.request_id
    logger.info(
        "decision_space_endpoint_stage_started request_id=%s hwnd=%s stage=control_discovery",
        request_id,
        hwnd,
    )
    discovery = get_window_controls(hwnd)

    if discovery.get("error"):
        logger.warning(
            "decision_space_endpoint_stage_failed request_id=%s hwnd=%s "
            "stage=control_discovery error=%s",
            request_id,
            hwnd,
            " ".join(str(discovery["error"]).split()),
        )
        raise HTTPException(status_code=400, detail=discovery["error"])

    logger.info(
        "decision_space_endpoint_stage_completed request_id=%s hwnd=%s stage=control_discovery",
        request_id,
        hwnd,
    )
    logger.info(
        "decision_space_endpoint_stage_started request_id=%s hwnd=%s stage=decision_space_build",
        request_id,
        hwnd,
    )
    decision_space = build_decision_space(discovery["controls"])
    logger.info(
        "decision_space_endpoint_stage_completed request_id=%s hwnd=%s "
        "stage=decision_space_build choices=%s",
        request_id,
        hwnd,
        decision_space["total_choices"],
    )
    return {
        "window": discovery["window"],
        "handle": hwnd,
        **decision_space,
    }


class DecisionRequest(BaseModel):
    hwnd: int
    instruction: str


def _decision_journal_entry(result):
    decision = result.get("decision")
    if not isinstance(decision, dict):
        decision = {}
    answers = decision.get("answers")
    if not isinstance(answers, dict):
        answers = {}
    answer = answers.get("next_action")
    if not isinstance(answer, dict):
        answer = {}
    choice_id = answer.get("choice")
    choices = result.get("choices")
    if not isinstance(choices, list):
        choices = []
    choice = next(
        (item for item in choices if item.get("id") == choice_id),
        None,
    )
    return {
        "step": 1,
        "choice_id": choice_id,
        "choice_label": choice.get("label") if choice else None,
        "confidence": answer.get("confidence"),
        "status": "decision_returned" if choice_id else "invalid_decision",
    }


def _record_decision_failure(journal, error, decision_ms):
    journal.append_decision(
        {
            "step": 1,
            "choice_id": None,
            "status": "decision_failed",
            "error": str(error),
        },
        decision_ms,
    )


@app.post("/decide")
def make_decision(request: DecisionRequest, http_request: Request):
    journal = RunJournal(
        request.instruction,
        request_id=http_request.state.request_id,
    )
    started = perf_counter()
    journal_written = False
    status = "failed"

    try:
        result = decide(
            hwnd=request.hwnd,
            instruction=request.instruction,
            journal=journal,
            step=1,
        )
        decision_ms = (perf_counter() - started) * 1000
        entry = _decision_journal_entry(result)
        journal.append_decision(entry, decision_ms)
        journal_written = True
        status = entry["status"]
        logger.info(
            "decision_selected request_id=%s run_id=%s choice_id=%s choice_label=%s "
            "confidence=%s status=%s duration_ms=%.1f screenshot=%s",
            http_request.state.request_id,
            journal.run_id,
            entry.get("choice_id"),
            entry.get("choice_label") or "(unavailable)",
            entry.get("confidence"),
            status,
            decision_ms,
            journal.screenshot_filename(entry["step"]) or "unavailable",
        )
        return result
    except ValueError as error:
        if not journal_written:
            _record_decision_failure(journal, error, (perf_counter() - started) * 1000)
            journal_written = True
        raise HTTPException(status_code=400, detail=str(error))
    except requests.RequestException as error:
        if not journal_written:
            _record_decision_failure(journal, error, (perf_counter() - started) * 1000)
            journal_written = True
        raise HTTPException(
            status_code=502,
            detail=f"d3 request failed: {str(error)}",
        )
    except Exception as error:
        if not journal_written:
            _record_decision_failure(journal, error, (perf_counter() - started) * 1000)
            journal_written = True
        raise
    finally:
        journal.finish(status, (perf_counter() - started) * 1000)


class ExecuteRequest(BaseModel):
    hwnd: int
    choice_id: str


@app.post("/execute")
def run_action(request: ExecuteRequest, http_request: Request):
    try:
        return execute_action(
            hwnd=request.hwnd,
            choice_id=request.choice_id,
            request_id=http_request.state.request_id,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))


@app.post("/agent/run")
def start_agent(request: DecisionRequest, http_request: Request):
    try:
        return run_agent(
            hwnd=request.hwnd,
            instruction=request.instruction,
            request_id=http_request.state.request_id,
        )
    except requests.RequestException as error:
        raise HTTPException(status_code=502, detail=str(error))
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))
