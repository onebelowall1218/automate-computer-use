import json
import logging
from typing import Literal
from time import perf_counter
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field, model_validator
import requests

from app.action_executor import (
    NeedsApprovalError,
    StaleExecutionError,
    WindowNotFoundError,
    execute_action,
)
from app.agent import (
    NotAwaitingHumanError,
    UnknownRunError,
    get_session,
    list_sessions,
    resume_agent,
    start_agent,
    total_metrics,
)
from app.decision_engine import decide
from app.decision_space import build_action_choices, system_choices
from app.logging_config import configure_logging
from app.models import ModelError, decider
from app.observation import observe, snapshot_controls
from app.run_journal import Run
from app.screen import capture_png
from app.windows import (
    get_active_window_controls,
    get_open_windows,
    get_window_controls,
    public_control_snapshot,
    public_window,
    resolve_window_id,
)

configure_logging()
logger = logging.getLogger(__name__)
app = FastAPI(title="Desktop Controller")


class DecisionRequest(BaseModel):
    instruction: str


class AgentRunRequest(DecisionRequest):
    mode: Literal["plan", "decision"] = "decision"
    background: bool = False
    max_steps: int | None = Field(default=None, ge=1, le=1000)


class AnswerRequest(BaseModel):
    choice_id: str | None = None
    text: str | None = None
    background: bool = False

    @model_validator(mode="after")
    def require_an_answer(self):
        if not (self.choice_id or (self.text and self.text.strip())):
            raise ValueError("Provide a choice_id or text.")
        return self


class ExecuteRequest(BaseModel):
    window_id: str
    choice_id: str
    approved: bool = False
    text: str | None = None


@app.middleware("http")
async def log_request(request: Request, call_next):
    request.state.request_id = request_id = uuid.uuid4().hex
    started = perf_counter()
    try:
        response = await call_next(request)
    except Exception as error:
        logger.error(
            "request_failed request_id=%s method=%s path=%s duration_ms=%.1f error_type=%s error=%s",
            request_id, request.method, request.url.path, (perf_counter() - started) * 1000,
            type(error).__name__, " ".join(str(error).split()),
        )
        raise
    logger.info(
        "request_completed request_id=%s method=%s path=%s status=%s duration_ms=%.1f",
        request_id, request.method, request.url.path, response.status_code,
        (perf_counter() - started) * 1000,
    )
    return response


@app.get("/health")
def health():
    return {"status": "running"}


@app.get("/screen")
def screen():
    try:
        return Response(content=capture_png(), media_type="image/png")
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))


@app.get("/controls")
def active_window_controls():
    return public_control_snapshot(get_active_window_controls())


@app.get("/windows")
def list_windows():
    return {"windows": [public_window(window) for window in get_open_windows()]}


@app.get("/windows/{window_id}/controls")
def window_controls(window_id: str):
    window = _require_window(window_id)
    discovery = get_window_controls(window["handle"])
    if discovery.get("error") == "Window not found":
        raise HTTPException(status_code=404, detail="Window not found")
    return public_control_snapshot({**discovery, "window_id": window_id})


@app.get("/windows/{window_id}/decision-space")
def decision_space(window_id: str):
    window = _require_window(window_id)
    try:
        controls = snapshot_controls(observe(window["handle"]))
    except Exception as error:
        raise HTTPException(status_code=400, detail=f"Window cannot be inspected: {error}")

    choices = build_action_choices(controls, window_id, window["title"])
    choices += system_choices()
    return {
        "window_id": window_id,
        "window": window["title"],
        "total_choices": len(choices),
        "choices": choices,
    }


@app.post("/decide")
def make_decision(request: DecisionRequest, http_request: Request):
    run = Run(request.instruction, http_request.state.request_id)
    status = "failed"
    try:
        decision = decide(request.instruction, [], run, decider())
        status = decision.status
        return decision.to_response(request.instruction)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except (ModelError, requests.RequestException) as error:
        raise HTTPException(status_code=502, detail=f"decision model failed: {error}")
    finally:
        run.finish(status)


@app.post("/execute")
def execute(request: ExecuteRequest):
    try:
        return execute_action(request.window_id, request.choice_id, approved=request.approved, text=request.text)
    except WindowNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error))
    except StaleExecutionError as error:
        raise HTTPException(status_code=409, detail=str(error))
    except NeedsApprovalError as error:
        raise HTTPException(status_code=403, detail=f"Needs approval: {error}")
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))


@app.post("/agent/run")
def run_agent(request: AgentRunRequest, http_request: Request):
    return _agent_call(start_agent, request.instruction, http_request.state.request_id, request.mode,
                       None, request.background, request.max_steps)


@app.post("/agent/runs/{run_id}/respond")
def respond_to_agent(run_id: str, answer: AnswerRequest):
    return _agent_call(resume_agent, run_id, answer.choice_id, answer.text, answer.background)


@app.get("/metrics")
def metrics():
    return total_metrics()


@app.get("/agent/runs")
def agent_runs():
    return {"runs": list_sessions()}


@app.get("/agent/runs/{run_id}/events")
def agent_events(run_id: str, after: int = 0):
    """Server-sent events of a run, from event number `after`; ends when the run finishes or needs a human."""
    run = _agent_call(lambda: get_session(run_id).run)

    def stream():
        seen = after
        while True:
            for event in run.events_after(seen):
                seen = event["seq"]
                yield f"data: {json.dumps(event)}\n\n"
                if event["type"] == "status" and event["status"] != "running":
                    return
            yield ": keep-alive\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.get("/agent/runs/{run_id}")
def agent_run(run_id: str):
    return _agent_call(lambda: get_session(run_id).to_response())


def _agent_call(function, *args):
    try:
        return function(*args)
    except UnknownRunError as error:
        raise HTTPException(status_code=404, detail=str(error))
    except NotAwaitingHumanError as error:
        raise HTTPException(status_code=409, detail=str(error))
    except requests.RequestException as error:
        raise HTTPException(status_code=502, detail=str(error))
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error))


def _require_window(window_id):
    window = resolve_window_id(window_id)
    if window is None:
        raise HTTPException(status_code=404, detail="Window not found")
    return window
