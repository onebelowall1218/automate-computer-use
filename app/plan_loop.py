import logging

import requests

from app.app_launcher import open_app
from app.checks import evaluate
from app.models import ModelError
from app.observation import observe, render, trim
from app.planner import Plan, build_prompt
from app.primitives import Outcome, run_primitive, wait_for
from app.questions import ask
from app.selectors import Selector
from app.windows import get_open_windows, match_windows

logger = logging.getLogger(__name__)

MAX_REPLANS = 3
MAX_PLAN_STEPS = 12
MAX_LISTED_WINDOWS = 15
OBSERVED_WINDOWS = 2
OBSERVED_CONTROLS = 80
CHECK_SECONDS = 2
REVIEW_PROMPT = (
    "The steps above ran but nothing checks the result. Look at the observation: if the goal is "
    "reached, answer done with a check that proves it; otherwise give the remaining steps."
)
READ_CHARS = 120
PARAMS = {
    "set_toggle": lambda s: {"on": s.on is not False},
    "set_value": lambda s: {"text": s.text or ""},
    "scroll": lambda s: {"direction": s.direction or "down"},
}


class NeedsHuman(Exception):
    def __init__(self, question):
        self.question = question


def run_plan(session, max_steps):
    """Plan with one text-only model call, run the steps with primitives, verify with checks."""
    run = session.run
    try:
        while len(run.steps) < max_steps:
            if session.cancel_requested:
                return {"status": "cancelled"}
            if session.replans > MAX_REPLANS:
                session.replans = 0
                return ask("The plan did not work after several tries. Continue to try again, or stop.")
            plan, session.pending_plan = session.pending_plan or _plan(session), None
            _infer_check_targets(plan)
            session.checks = plan.checks or session.checks
            if plan.status == "stuck":
                if session.progress and session.progress[-1] == REVIEW_PROMPT:
                    return {"status": "completed", "message": f"Done, but nothing was verified: {plan.reason}"}
                if session.progress or session.stuck_retried:
                    return ask(plan.reason or "The planner could not find a way to do this.")
                session.stuck_retried = True
                session.progress.append("You said stuck before trying anything. Try the most direct control.")
                continue

            state = _run_steps(session, plan)
            if state == "failed":
                session.replans += 1
            elif state == "ok":
                checks = plan.checks or session.checks
                failures = _verify(session, checks)
                if not checks and not session.reviewed:
                    session.reviewed = True
                    session.progress.append(REVIEW_PROMPT)
                    continue
                if not checks:
                    return {"status": "completed", "message": "Done, but nothing was verified."}
                if not failures:
                    return {"status": "completed", "message": f"Verified {len(checks)} check(s)."}
                session.replans += 1
    except NeedsHuman as pause:
        return pause.question
    except (ModelError, requests.RequestException) as error:
        return {"status": "error", "message": f"The planner failed: {error}"}
    return {"status": "max_steps_reached", "message": "The agent reached its step limit."}


def _plan(session):
    windows = get_open_windows()
    with session.run.step("plan") as step:
        titles = [w["title"] for w in windows][:MAX_LISTED_WINDOWS]
        observations = _observations(session, windows)
        system, user = build_prompt(session.instruction, titles, observations, session.progress)
        result = session.llm.ask_json(Plan, system, user)
        plan = result.value
        step.model, step.input_tokens, step.output_tokens = result.model or None, result.prompt_tokens, result.output_tokens
        step.label = f"{plan.status}: {len(plan.steps)} step(s), {len(plan.checks)} check(s), {result.seconds:.1f}s"
        step.detail = plan.model_dump_json(exclude_none=True, exclude_defaults=True, indent=2)
    return plan


def _observations(session, windows):
    alive = [w for w in windows if w["handle"] in session.touched]
    keywords = session.instruction.split()
    chosen = alive[-OBSERVED_WINDOWS:] or _best_matches(session.instruction, windows)
    session.observed = [w["handle"] for w in chosen]
    return {
        w["title"]: render(trim(observe(w["handle"], include_static=True), keywords, OBSERVED_CONTROLS), refs=False)
        for w in chosen
    }


def _best_matches(instruction, windows):
    """Windows the instruction most likely refers to: a whole title named outright beats shared words."""
    text = instruction.lower()
    words = {word.strip(".,?!\"'") for word in text.split()}

    def score(window):
        title = window["title"].lower()
        app_name = title.rsplit(" - ", 1)[0] if " - " in title else title
        return len(words & set(title.split())) + (3 if app_name and app_name in text else 0)

    ranked = sorted(((score(w), w) for w in windows), key=lambda pair: -pair[0])
    return [w for points, w in ranked[:OBSERVED_WINDOWS] if points]


def _infer_check_targets(plan):
    """A state check that names no control is about the control the last step acted on."""
    last = next((s for s in reversed(plan.steps) if s.target), None)
    for check in plan.checks:
        if check.kind == "state_is" and not check.target and last:
            check.target = last.target


def _run_steps(session, plan):
    """Run steps in order. Returns ok, replan (the UI will change) or failed."""
    steps = plan.steps[:MAX_PLAN_STEPS]
    for index, planned in enumerate(steps):
        if session.cancel_requested:
            return "failed"
        try:
            outcome = _execute(session, planned)
        except NeedsHuman:
            session.pending_plan = plan.model_copy(update={"steps": steps[index:]})
            raise
        if outcome.status in {"failed", "blocked"}:
            return "failed"
        if planned.action == "launch" and index < len(steps) - 1:
            return "replan"
    return "ok"


def _execute(session, planned):
    key = _key(planned)
    window = _window_for(session, planned) if planned.action != "launch" else None
    with session.run.step("execute") as step:
        step.choice_id = key
        step.label = _describe(planned)
        if planned.action == "launch":
            outcome = _launch(session, planned, key in session.approved)
        elif window is None:
            outcome = Outcome("failed", f'no window matches "{planned.window or "the current task"}"')
        else:
            outcome = _act(session, planned, window, key)
        step.status = outcome.status
        step.label += f" -> {outcome.evidence}"
        if outcome.status == "ok" and planned.action == "read":
            step.label += f": {str(outcome.value)[:READ_CHARS]}"
        session.progress.append(f"{step.label} [{outcome.status}]")
    if outcome.status == "blocked":
        session.blocked, session.approval_message = key, step.label
        raise NeedsHuman(ask(f"Approval needed: {step.label}", approval=True))
    return outcome


def _launch(session, planned, approved):
    outcome = open_app(planned.app, session.actuator, approved)
    if outcome.ok:
        session.touched.append(outcome.value["handle"])
    return outcome


def _act(session, planned, window, key):
    selector = Selector(**planned.target.model_dump()) if planned.target else Selector()
    params = PARAMS.get(planned.action, lambda s: {})(planned)
    session.touched.append(window["handle"])
    return run_primitive(planned.action, window["handle"], selector, approved=key in session.approved,
                         actuator=session.actuator, **params)


def _window_for(session, planned):
    """The one window this step acts on; asks the human when several match, None when none do."""
    windows = get_open_windows()
    if planned.window:
        matches = match_windows(planned.window, windows)
    else:
        shown = session.observed or session.touched
        matches = [w for w in windows if w["handle"] in shown][-1:]
    if len(matches) > 1:
        pinned = next((w for w in matches if w["window_id"] == session.pinned_window_id), None)
        if pinned is None:
            raise NeedsHuman(ask(f'Several windows match "{planned.window}". Which one?', matches))
        return pinned
    return matches[0] if matches else None


def _verify(session, checks):
    failures = []
    for check in checks:
        with session.run.step("verify") as step:
            passed, evidence = _settle(check, _default_window(session))
            step.status = "ok" if passed else "failed"
            step.label = f'{check.kind} "{check.expected}" in {check.window or "any window"}: {evidence}'
            session.progress.append(f"check {step.label} [{step.status}]")
        if not passed:
            failures.append(step.label)
    return failures


def _default_window(session):
    """The window the last step acted on, for checks whose window cannot be found by title."""
    windows = {w["handle"]: w for w in get_open_windows()}
    return next((windows[h] for h in reversed(session.touched) if h in windows), None)


def _settle(check, default_window):
    """Give the UI a moment to update before calling a check failed."""
    result = [False, "not evaluated"]

    def passed():
        result[:] = evaluate(check, default_window)
        return result[0]

    wait_for(passed, CHECK_SECONDS, interval=0.5)
    return result


def _key(planned):
    return f"{planned.action}|{planned.target.name if planned.target else ''}|{planned.window or ''}"


def _describe(planned):
    target = planned.target.name or planned.target.control_type if planned.target else ""
    detail = planned.app or planned.text or ""
    return " ".join(filter(None, [planned.action, target, detail, f"in {planned.window}" if planned.window else ""]))
