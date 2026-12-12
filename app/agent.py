from collections import Counter
import logging

from app.decision_loop import run_decision
from app.models import decider, planner_llm
from app.plan_loop import run_plan
from app.questions import APPROVE_OPTION, CONTINUE_OPTION
from app.run_journal import Run

logger = logging.getLogger(__name__)

MAX_STEPS = 30
LOOPS = {"decision": run_decision, "plan": run_plan}

SESSIONS: dict[str, "AgentSession"] = {}


class UnknownRunError(LookupError):
    pass


class NotAwaitingHumanError(ValueError):
    pass


class AgentSession:
    """One agent run that can pause for a human answer and resume from where it stopped."""

    def __init__(self, instruction, request_id=None, mode="decision", llm=None, decision_model=None):
        self.instruction = instruction
        self.mode = mode
        self.llm = llm or (planner_llm() if mode == "plan" else None)
        self.decider = decision_model or (decider() if mode == "decision" else None)
        self.run = Run(instruction, request_id)
        self.status = "running"
        self.message = None
        self.question = None
        self.pinned_window_id = None
        self.approved = set()
        self.blocked = None
        self.approval_message = None
        self.progress = []
        self.touched = []
        self.pending_plan = None
        self.checks = []
        self.stuck_retried = False
        self.reviewed = False
        self.cancel_requested = False
        self.observed = []
        self.replans = 0

    @property
    def run_id(self):
        return self.run.run_id

    def advance(self):
        """Run the loop until the task ends or a human is needed."""
        self.status, self.message, self.question = "running", None, None
        outcome = {"status": "failed"}
        try:
            outcome = LOOPS[self.mode](self, MAX_STEPS)
        finally:
            self.status = outcome["status"]
            self.message = outcome.get("message")
            self.question = outcome.get("question")
            if self.status == "awaiting_human":
                self.run.pause(self.message)
            else:
                self.run.finish(self.status, self.message)
        return self

    def cancel(self):
        """Ask a running loop to stop at its next step boundary."""
        self.cancel_requested = True

    def respond(self, choice_id=None, text=None):
        if self.status != "awaiting_human":
            raise NotAwaitingHumanError("This run is not waiting for a human answer.")

        options = {option["id"]: option["label"] for option in self.question["options"]}
        with self.run.step("human") as step:
            step.choice_id = choice_id
            step.label = " - ".join(filter(None, [options.get(choice_id), text]))
        self.progress.append(f"human answered: {step.label}")

        if choice_id == "stop":
            self.status, self.message, self.question = "cancelled", None, None
            self.run.finish(self.status)
            return self
        if choice_id == APPROVE_OPTION["id"]:
            self.approved.add(self.blocked)
        elif choice_id in options and choice_id != CONTINUE_OPTION["id"]:
            self.pinned_window_id = choice_id
        return self.advance()

    def summary(self):
        return {"run_id": self.run_id, "instruction": self.instruction,
                "status": self.status, "question": self.question}

    def to_response(self):
        response = {**self.summary(), "history": self.run.history(), "metrics": self.run.metrics()}
        if self.message:
            response["message"] = self.message
        return response


def start_agent(instruction, request_id=None, mode="decision", llm=None):
    session = AgentSession(instruction, request_id, mode, llm)
    SESSIONS[session.run_id] = session
    return session.advance().to_response()


def resume_agent(run_id, choice_id=None, text=None):
    return get_session(run_id).respond(choice_id, text).to_response()


def get_session(run_id):
    if run_id not in SESSIONS:
        raise UnknownRunError("Run not found.")
    return SESSIONS[run_id]


def total_metrics():
    """Model usage across every run since the server started."""
    totals = Counter()
    for session in SESSIONS.values():
        totals.update(session.run.metrics())
    return {"runs": len(SESSIONS), **{name: round(value, 2) for name, value in totals.items()}}


def list_sessions():
    sessions = [session.summary() for session in SESSIONS.values()]
    return sorted(sessions, key=lambda item: item["status"] != "awaiting_human")
