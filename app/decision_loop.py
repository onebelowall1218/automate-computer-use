import time

import requests

from app.action_executor import NeedsApprovalError, execute_action
from app.app_launcher import open_app
from app.decision_engine import decide
from app.decision_space import OPEN_APP
from app.models import ModelError, planner_llm
from app.questions import ask

WAIT_SECONDS = 2
MAX_OPEN_ATTEMPTS = 2
TITLE_CHARS = 40
READ_CHARS = 200
REPEATED_ACTION_MESSAGE = "The same action was just run again. If the task is already done, stop it; otherwise continue."


def run_decision(session, max_steps):
    """Ask the decision model for one action at a time until the task ends or a human is needed."""
    run = session.run
    while len(run.steps) < max_steps:
        if session.cancel_requested:
            return {"status": "cancelled"}
        pinned, session.pinned_window_id = session.pinned_window_id, None
        try:
            decision = decide(session.instruction, run.history(), run, session.decider, pinned, planner_llm)
        except (ModelError, requests.RequestException) as error:
            return {"status": "error", "message": f"The decision model failed: {error}"}

        if decision.status == "awaiting_human":
            return ask(decision.message, None if decision.window else decision.windows)
        if decision.status == "invalid_decision":
            return {"status": "error", "message": decision.message}

        choice = decision.choice
        if choice["id"] == "system_complete":
            return {"status": "completed"}
        if choice["id"] == "system_wait":
            with run.step("wait"):
                time.sleep(WAIT_SECONDS)
        elif choice["id"] == OPEN_APP:
            if session.open_failures[decision.text] >= MAX_OPEN_ATTEMPTS:
                return ask(f'I could not open "{decision.text}". Open it yourself, then continue.')
            if not _open_app(session, decision.text):
                return ask(f"Approval needed: {session.approval_message}", approval=True)
        elif run.just_executed(choice["id"]):
            return ask(REPEATED_ACTION_MESSAGE)
        elif not _execute(session, decision):
            return ask(f"Approval needed: {session.approval_message}", approval=True)

    return {"status": "max_steps_reached", "message": "The agent reached its step limit."}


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
            step.label += f" -> {result['evidence']}"
            if result["value"]:
                step.label += f": {str(result['value'])[:READ_CHARS]}"
        except NeedsApprovalError as error:
            step.status, step.error = "blocked", str(error)
            session.blocked, session.approval_message = choice["id"], f"{choice['label']} ({error})"
            return False
        except Exception as error:
            step.fail(error)
    return True
