import logging
import time

import requests

from app.action_executor import NeedsApprovalError, execute_action
from app.app_launcher import open_app
from app.decision_engine import Extras, decide
from app.decision_space import LLM_HELP, OPEN_APP, SWITCH_WINDOW
from app.pointing import DRAG, POINT, control_at, window_area
from app.policy import needs_human
from app.observation import observe
from app.screen import capture_origin, capture_png, changed
from app.gates import MIN_LLM_HELPS, AnswerUnavailable, end_gate, llm_help, start_gate
from app.models import ModelError, planner_llm
from app.questions import ask

logger = logging.getLogger(__name__)

WAIT_SECONDS = 2
MAX_OPEN_ATTEMPTS = 2
POINT_SETTLE_SECONDS = 0.6
MAX_DRAG_TRIES, DRAG_MARGIN = 2, 12
MAX_CHOICE_FAILURES = 2  # a choice that failed this many times in a row is no longer offered
MIN_COMPLETE_CONFIDENCE = 0.6
LOW_CONFIDENCE_NOTE = "You chose to finish with low confidence. Check that the screen proves the task is done; otherwise continue."
UNSURE_MESSAGE = "I am not sure the task is done. Continue, or stop."
TITLE_CHARS = 40
READ_CHARS = 200
REPEATED_ACTION_MESSAGE = "The same action was just run again. If the task is already done, stop it; otherwise continue."


def run_decision(session, max_steps):
    """Ask the decision model for one action at a time until the task ends or a human is needed."""
    run = session.run
    if session.gates and not session.gated:
        session.gated = True
        _guarded(start_gate, session)
    while len(run.steps) < max_steps:
        if session.cancel_requested:
            return {"status": "cancelled"}
        pinned, session.pinned_window_id = session.pinned_window_id, None
        try:
            decision = decide(session.instruction, run.history(), run, session.decider, pinned, planner_llm, _extras(session))
        except (ModelError, requests.RequestException) as error:
            return {"status": "error", "message": f"The decision model failed: {error}"}
        session.note, session.advice_left, session.pin_windows = "", max(0, session.advice_left - 1), None
        session.last_window = decision.window or session.last_window

        if decision.status == "awaiting_human":
            return ask(decision.message, None if decision.window else decision.windows)
        if decision.status == "invalid_decision":
            return {"status": "error", "message": decision.message}

        choice = decision.choice
        session.last_was_help = choice["id"] == LLM_HELP
        if choice["id"] == "system_complete":
            if decision.confidence is not None and decision.confidence < MIN_COMPLETE_CONFIDENCE:
                if session.complete_rechecked:
                    session.complete_rechecked = False
                    return ask(UNSURE_MESSAGE)
                session.complete_rechecked, session.note = True, LOW_CONFIDENCE_NOTE
                if _extras(session).allow_llm_help:  # a finish the decision model doubts is exactly what an LLM can check
                    llm_help(session, decision.window)
                continue
            session.complete_rechecked = False
            try:
                message = _guarded(end_gate, session) if session.gates else None
            except AnswerUnavailable as error:
                return {"status": "error", "message": str(error)}
            return {"status": "completed", "message": _with_unconfirmed(run, message)}
        if choice["id"] == LLM_HELP:
            llm_help(session, decision.window)
        elif choice["id"] == SWITCH_WINDOW:
            _switch_window(session)
            continue
        elif choice["id"] == "system_wait":
            if decision.point_missed:  # after repeated misses system_point is no longer offered
                session.failures[decision.point_missed] += 1
            with run.step("wait"):
                time.sleep(WAIT_SECONDS)
        elif choice["id"] == OPEN_APP:
            if session.open_failures[decision.text] >= MAX_OPEN_ATTEMPTS:
                return ask(f'I could not open "{decision.text}". Open it yourself, then continue.')
            if not _open_app(session, decision.text):
                return ask(f"Approval needed: {session.approval_message}", approval=True)
        elif choice["id"] in (POINT, DRAG):
            if run.just_executed(_point_key(decision)):
                return ask(REPEATED_ACTION_MESSAGE)
            if not _click_point(session, decision):
                return ask(f"Approval needed: {session.approval_message}", approval=True)
        elif run.just_executed(choice["id"]):
            return ask(REPEATED_ACTION_MESSAGE)
        elif not _execute(session, decision):
            return ask(f"Approval needed: {session.approval_message}", approval=True)
        _keep_window(session, decision)

    return {"status": "max_steps_reached", "message": "The agent reached its step limit."}


def _extras(session):
    """What this decision gets besides the screen: the LLM outline or advice, choices to avoid, and whether an LLM may be asked."""
    avoid = frozenset(choice_id for choice_id, count in session.failures.items() if count >= MAX_CHOICE_FAILURES)
    may_ask = (session.gates and session.llm_helps < max(MIN_LLM_HELPS, session.max_steps // 10) and not session.llm_help_failed
               and not session.last_was_help)
    return Extras(session.outline, session.advice if session.advice_left else "", session.note, avoid, may_ask, session.actuator.can_point,
                  session.perception, session.pin_windows)


def _keep_window(session, decision):
    """Next step reuses this window, skipping the window choice, while the same windows stay open and nothing failed."""
    if decision.window and not session.failures:
        session.pinned_window_id = decision.window["window_id"]
        session.pin_windows = frozenset(w["window_id"] for w in decision.windows)


def _switch_window(session):
    with session.run.step("execute") as step:
        step.choice_id, step.label = SWITCH_WINDOW, "Look at a different window"


def _with_unconfirmed(run, message):
    """Completion is the decision model's claim; say so when the last action showed no visible effect."""
    last = next((step for step in reversed(run.steps) if step.kind == "execute"), None)
    if last is None or last.status == "ok":
        return message
    return f"{message or 'Done.'} The last action ({last.status}) showed no confirmed effect, so check the screen."


def _guarded(function, session):
    """A gate is an extra: if its decision model fails the run goes on without it."""
    try:
        return function(session)
    except (ModelError, requests.RequestException) as error:
        logger.warning("gate_failed gate=%s error=%s", function.__name__, " ".join(str(error).split())[:200])
        return None


def _point_key(decision):
    start = f"{decision.point[0]},{decision.point[1]}"
    return f"{POINT}:{start}" if decision.point_end is None else f"{DRAG}:{start}>{decision.point_end[0]},{decision.point_end[1]}"


def _click_point(session, decision):
    """Click (or drag between) the screen points found on the screen, as one step. Returns False when a human must approve it first."""
    x, y = decision.point
    key, window = _point_key(decision), decision.window
    action = "Click at" if decision.point_end is None else "Drag from"
    with session.run.step("execute") as step:
        step.choice_id, step.label = key, f"{action} ({x}, {y}) in {window['title'][:TITLE_CHARS]}" + (f" to {decision.point_end}" if decision.point_end else "")
        try:
            control = control_at(observe(window["handle"], clickable=True).controls, (x, y))
            reason = None if key in session.approved else _risk(control, decision.target)
            if reason:
                step.status, step.error = "blocked", reason
                session.blocked, session.approval_message = key, f"{step.label} ({reason})"
                return False
            area, origin = (_drag_area(decision) if decision.point_end else window_area(window)), capture_origin()
            for attempt in range(MAX_DRAG_TRIES if decision.point_end else 1):
                before = capture_png()
                if decision.point_end:
                    session.actuator.drag_at(decision.point, decision.point_end, window["handle"], "drag")
                else:
                    session.actuator.click_at(x, y, window["handle"], control.name if control else "point")
                time.sleep(POINT_SETTLE_SECONDS)
                moved = changed(before, capture_png(), area, origin)
                if moved:
                    break  # a freshly opened canvas can ignore its first press, so a drag that drew nothing is tried once more
            step.status = "ok" if moved else "uncertain"
            step.label += " -> the screen changed" if moved else " -> no visible change"
            session.failures.clear()
        except Exception as error:
            step.fail(error)
            session.failures[key.split(":")[0]] += 1
    return True


def _drag_area(decision):
    """The screen rectangle a drag should change: between its two spots, a little wider."""
    (x1, y1), (x2, y2) = decision.point, decision.point_end
    return min(x1, x2) - DRAG_MARGIN, min(y1, y2) - DRAG_MARGIN, max(x1, x2) + DRAG_MARGIN, max(y1, y2) + DRAG_MARGIN


def _risk(*targets):
    """Why a human must approve a click on any of these (a UIA control, or the label of a found box); None when none is risky."""
    return next(filter(None, (needs_human("click", target) for target in targets if target)), None)


def _open_app(session, name):
    """Open the app from the Start menu as one step and pin its window. Returns False when a human must approve it first."""
    key = f"{OPEN_APP}:{name}"
    with session.run.step("execute") as step:
        step.choice_id, step.label = key, f'Open "{name}" from the Start menu'
        outcome = open_app(name, session.actuator, approved=key in session.approved)
        step.status, step.label = outcome.status, f"{step.label} -> {outcome.evidence}"
        if outcome.ok:
            session.pinned_window_id = outcome.value["window_id"]
        elif outcome.status == "blocked":
            session.blocked, session.approval_message = key, step.label
            return False
        else:
            session.open_failures[name] += 1
    return True


def _execute(session, decision):
    """Run the chosen action as one step. Returns False when a human must approve it first."""
    choice = decision.choice
    with session.run.step("execute") as step:
        step.choice_id = choice["id"]
        step.label = f"{choice['label']} in {choice['window_title'][:TITLE_CHARS]}" + (f' "{decision.text}"' if decision.text else "")
        try:
            result = execute_action(decision.window["window_id"], choice["id"], expected_window=decision.window,
                                    approved=choice["id"] in session.approved, text=decision.text,
                                    actuator=session.actuator)
            step.status = result["status"]
            session.failures.clear()
            step.label += f" -> {result['evidence']}"
            if result["value"]:
                step.label += f": {str(result['value'])[:READ_CHARS]}"
        except NeedsApprovalError as error:
            step.status, step.error = "blocked", str(error)
            session.blocked, session.approval_message = choice["id"], f"{choice['label']} ({error})"
            return False
        except Exception as error:
            step.fail(error)
            session.failures[choice["id"]] += 1
    return True
