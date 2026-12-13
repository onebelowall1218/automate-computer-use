from collections import Counter
import logging
import os
import threading

from app.actuators import create_actuator
from app.decision_loop import run_decision
from app.models import decider, planner_llm
from app.perception import Perception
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

    def __init__(self, instruction, request_id=None, mode="decision", llm=None, decision_model=None, actuator=None, max_steps=None):
        self.instruction = instruction
        self.max_steps = max_steps or MAX_STEPS
        self.mode = mode
        self.llm = llm or (planner_llm() if mode == "plan" else None)
        self.decider = decision_model or (decider() if mode == "decision" else None)
        self.run = Run(instruction, request_id)
        self.actuator = actuator or create_actuator(notify=self.run.emit)
        self.status = "running"
        self.message = None
        self.question = None
        self.pinned_window_id = None
        self.pin_windows = None
        self.perception = Perception()
        self.approved = set()
        self.open_failures = Counter()
        self.failures = Counter()  # consecutive failures per choice id
        self.gates = os.environ.get("LLM_GATES", "1") != "0"
        self.gated = False
        self.outline, self.advice, self.advice_left, self.note = [], "", 0, ""
        self.llm_helps, self.llm_help_failed, self.last_was_help = 0, False, False
        self.last_window = None
        self.complete_rechecked = False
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
        self.run.emit("status", status="running", run_id=self.run_id)
        outcome = {"status": "failed"}
        try:
            outcome = LOOPS[self.mode](self, self.max_steps)
        finally:
            self.status = outcome["status"]
            self.message = outcome.get("message")
            self.question = outcome.get("question")
            if self.status == "awaiting_human":
                self.run.pause(self.message)
            else:
                self.run.finish(self.status, self.message)
            if self.actuator:
                self.actuator.close()
            self.run.emit("status", status=self.status, run_id=self.run_id, message=self.message,
                          question=self.question, metrics=self.run.metrics())
        return self

    def advance_in_background(self):
        """Run `advance` on its own thread so callers can follow the run through its events."""
        self.status = "running"
        threading.Thread(target=self._advance_quietly, daemon=True).start()
        return self

    def _advance_quietly(self):
        try:
            self.advance()
        except Exception:
            logger.exception("background_run_failed run_id=%s", self.run_id)

    def cancel(self):
        """Ask a running loop to stop at its next step boundary."""
        self.cancel_requested = True

    def respond(self, choice_id=None, text=None, background=False):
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
        return self.advance_in_background() if background else self.advance()

    def summary(self):
        return {"run_id": self.run_id, "instruction": self.instruction,
                "status": self.status, "question": self.question, "events": len(self.run.events)}

    def to_response(self):
        response = {**self.summary(), "history": self.run.history(limit=None), "metrics": self.run.metrics()}
        if self.message:
            response["message"] = self.message
        return response


def start_agent(instruction, request_id=None, mode="decision", llm=None, background=False, max_steps=None):
    session = AgentSession(instruction, request_id, mode, llm, max_steps=max_steps)
    SESSIONS[session.run_id] = session
    return (session.advance_in_background() if background else session.advance()).to_response()


def resume_agent(run_id, choice_id=None, text=None, background=False):
    return get_session(run_id).respond(choice_id, text, background).to_response()


def get_session(run_id):
    if run_id not in SESSIONS:
        raise UnknownRunError("Run not found.")
    return SESSIONS[run_id]


def total_metrics():
    """Model usage across every run since the server started."""
    totals, by_model, widest = Counter(), {}, 0
    for session in SESSIONS.values():
        metrics = session.run.metrics()
        for model, usage in metrics.pop("by_model").items():
            by_model.setdefault(model, Counter()).update(usage)
        metrics.pop("by_level")
        widest = max(widest, metrics.pop("choices_max"))
        metrics.pop("choices_avg")
        totals.update(metrics)
    return {"runs": len(SESSIONS), **{name: round(value, 2) for name, value in totals.items()},
            "choices_max": widest,
            "by_model": {model: {name: round(value, 2) for name, value in usage.items()} for model, usage in by_model.items()}}


def list_sessions():
    sessions = [session.summary() for session in SESSIONS.values()]
    return sorted(sessions, key=lambda item: item["status"] != "awaiting_human")
