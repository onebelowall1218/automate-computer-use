from datetime import datetime
import json
from pathlib import Path
from threading import Thread
from time import perf_counter

from app import agent
from app.models import create_decider, create_llm
from app.windows import get_open_windows
from evals.env import Env, TaskFailed

RESULTS = Path(__file__).parent / "results"
MODEL_KINDS = {"plan", "window_selection", "action_routing", "action_selection", "text_selection"}
CANCEL_SECONDS = 90
OWN_WINDOWS = ("Calculator", "Eval Links Page", "Subscribed", "Playing", "Typed")


def run_task(task, mode="script", timeout=300, model=None):
    if mode != "script" and not task.instruction:
        return {"id": task.id, "status": "skipped", "detail": "no agent instruction", "seconds": 0}
    blocking = _blocking_window(task)
    if blocking:
        return {"id": task.id, "status": "skipped", "detail": f'close "{blocking}" first', "seconds": 0}

    env, started = Env(), perf_counter()
    result = {"id": task.id, "mode": mode}
    try:
        if mode == "script":
            task.run(env)
            result["status"], result["detail"] = "pass", ""
        else:
            result.update(_run_agent(task, env, mode, timeout, model))
    except TaskFailed as error:
        result["status"], result["detail"] = "fail", str(error)
    except Exception as error:
        result["status"], result["detail"] = "error", f"{type(error).__name__}: {error}"
    finally:
        env.cleanup()

    result["seconds"] = round(perf_counter() - started, 1)
    if mode == "script":
        result.update(llm_calls=0, primitive_calls=len(env.steps), steps=[vars(s) for s in env.steps])
    return result


def _run_agent(task, env, mode, timeout, model):
    if task.setup:
        task.setup(env)
    known = {w["handle"] for w in get_open_windows()}
    llm = create_llm(model) if model and mode == "plan" else None
    decision_model = create_decider(model) if model and mode == "decision" else None
    session = agent.AgentSession(task.instruction, mode=mode, llm=llm, decision_model=decision_model)
    agent.SESSIONS[session.run_id] = session
    worker = Thread(target=session.advance, daemon=True)
    worker.start()
    worker.join(timeout)
    timed_out = worker.is_alive()
    if timed_out:
        session.cancel()
        worker.join(CANCEL_SECONDS)
    env.adopt_new_windows(known, OWN_WINDOWS)
    if timed_out:
        return {"status": "fail", "detail": f"timed out after {timeout}s", **_metrics(session)}

    agent_status = session.status
    try:
        if task.verify:
            task.verify(env)
        status, detail = "pass", ""
    except TaskFailed as error:
        status, detail = "fail", str(error)
    detail = detail or (f"agent status {agent_status}" if agent_status != "completed" else "")
    if status == "pass" and agent_status != "completed":
        status = "fail"
    return {"status": status, "detail": detail, "agent_status": agent_status,
            "message": session.message, **_metrics(session)}


def _metrics(session):
    steps = session.run.steps
    model = [s for s in steps if s.kind in MODEL_KINDS]
    return {
        "llm_calls": len(model),
        "llm_seconds": round(sum(s.duration_ms for s in model) / 1000, 1),
        "replans": sum(s.kind == "plan" for s in steps) - 1 if any(s.kind == "plan" for s in steps) else 0,
        "steps": [s.summary() for s in steps],
    }


def run_all(tasks, mode="script", timeout=300, model=None):
    results = []
    for task in tasks:
        print(f"running {task.id} [{mode}] ...", flush=True)
        results.append(run_task(task, mode, timeout, model))
        print(_summary_line(results[-1]), flush=True)
    path = _save(results, mode)
    passed = sum(result["status"] == "pass" for result in results)
    print(f"\n{passed}/{len(results)} passed. Results: {path}")
    _print_totals(results)
    return results


def _blocking_window(task):
    if not task.needs_no:
        return None
    return next((w["title"] for w in get_open_windows() if w["title"].endswith(task.needs_no)), None)


def _summary_line(result):
    line = f"  {result['status'].upper():7} {result['id']} ({result['seconds']}s"
    if "llm_calls" in result:
        line += f", {result['llm_calls']} LLM"
    return line + ")" + (f" - {result['detail']}" if result.get("detail") else "")


def _print_totals(results):
    ran = [r for r in results if r["status"] != "skipped"]
    if not ran:
        return
    times = sorted(r["seconds"] for r in ran)
    calls = sum(r.get("llm_calls", 0) for r in ran)
    print(f"median {times[len(times) // 2]}s, {calls / len(ran):.1f} LLM calls per task")


def _save(results, mode):
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{datetime.now():%Y%m%d-%H%M%S}-{mode}.json"
    path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return path
