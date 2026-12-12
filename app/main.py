
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
import mss
import mss.tools

from app.control_discovery import get_active_window_controls

app = FastAPI(title="Desktop Controller")


@app.get("/health")
def health():
    return {"status": "running"}

# 1. Capture Screen
@app.get("/screen")
def capture_screen():
    try:
        with mss.mss() as sct:
            # Capture primary monitor
            monitor = sct.monitors[1]
            screenshot = sct.grab(monitor)

            image = mss.tools.to_png(
                screenshot.rgb,
                screenshot.size
            )

            return Response(
                content=image,
                media_type="image/png"
            )

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=str(e)
        )



# 2. Capture Controls
@app.get("/controls")
def get_controls():
    return get_active_window_controls()
  
# 3. Get Windows
from app.control_discovery import (
    get_open_windows,
    get_active_window_controls
)

@app.get("/windows")
def list_windows():
    return {"windows": get_open_windows()}
  
# 4. Get Windows Controls
from app.control_discovery import get_window_controls

@app.get("/windows/{hwnd}/controls")
def capture_window_controls(hwnd: int):
    return get_window_controls(hwnd)
  
# 5. Decision Space Builder

from app.control_discovery import get_window_controls
from app.decision_space import build_decision_space


@app.get("/windows/{hwnd}/decision-space")
def get_decision_space(hwnd: int):
    discovery = get_window_controls(hwnd)

    if discovery.get("error"):
        raise HTTPException(
            status_code=400,
            detail=discovery["error"]
        )

    return {
        "window": discovery["window"],
        "handle": hwnd,
        **build_decision_space(discovery["controls"])
    }


# 6. Decision Engine
from pydantic import BaseModel
from app.decision_engine import decide
import requests

class DecisionRequest(BaseModel):
    hwnd: int
    instruction: str


@app.post("/decide")
def make_decision(request: DecisionRequest):
    try:
        return decide(
            hwnd=request.hwnd,
            instruction=request.instruction
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except requests.RequestException as e:
        raise HTTPException(
            status_code=502,
            detail=f"d3 request failed: {str(e)}"
        )

# 7. Action Executor
from app.action_executor import execute_action

class ExecuteRequest(BaseModel):
    hwnd: int
    choice_id: str
    
@app.post("/execute")
def run_action(request: ExecuteRequest):
    try:
        return execute_action(
            hwnd=request.hwnd,
            choice_id=request.choice_id
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# 8. Agent
from app.agent import run_agent


@app.post("/agent/run")
def start_agent(request: DecisionRequest):
    try:
        return run_agent(
            hwnd=request.hwnd,
            instruction=request.instruction
        )
    except requests.RequestException as e:
        raise HTTPException(status_code=502, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))