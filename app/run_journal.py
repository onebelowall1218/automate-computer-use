import json
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape
import logging
from pathlib import Path
import threading
from time import perf_counter, time
import uuid

logger = logging.getLogger(__name__)

LOG_ROOT = Path(__file__).resolve().parent.parent / "logs" / "runs"
HISTORY_LIMIT = 12
HISTORY_KINDS = {"execute", "wait", "human", "verify"}
LLM_KINDS = {"plan", "text", "outline", "llm_help", "answer", "vision_find"}  # steps answered by an LLM; every other model step is a decision call
NESTED_METRICS = {"by_model", "by_level"}
ACTION_KINDS = {"execute", "wait", "verify", "scan", "element_marked"}  # System 0 work: no model
LOW_CONFIDENCE = 0.5


def level_of(kind):
    """Which level did this step: 0 acts, scans and checks, 1A chooses, 1B finds a missing box, 2 writes (an LLM), human answers."""
    if kind == "vision_find":
        return "1B"
    if kind in LLM_KINDS:
        return "2"
    if kind in ACTION_KINDS:
        return "0"
    return "human" if kind == "human" else "1A"


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def one_line(value):
    return " ".join(str(value).split()) if value is not None else ""


@dataclass
class Step:
    """One unit of work: a single model call, action execution or wait."""

    number: int
    kind: str
    choice_id: str | None = None
    label: str | None = None
    confidence: float | None = None
    status: str = "ok"
    error: str | None = None
    duration_ms: float = 0.0
    screenshot: str | None = None
    detail: str | None = None  # raw plan JSON or similar, written to the journal
    model: str | None = None  # set on steps that called a decision model or an LLM
    input_tokens: int = 0
    output_tokens: int = 0
    fallback: bool = False  # answered by a fallback model
    choices: int = 0  # options the model was offered

    @property
    def level(self):
        return level_of(self.kind)

    @property
    def is_llm(self):
        return self.kind in LLM_KINDS

    def fail(self, error):
        self.status, self.error = "failed", str(error)

    def summary(self):
        summary = {"step": self.number, "kind": self.kind, "choice_id": self.choice_id,
                   "label": self.label, "status": self.status}
        if self.error:
            summary["error"] = self.error
        return summary


class Run:
    """Numbers, times, logs and journals every step of one request."""

    def __init__(self, instruction, request_id=None, root=None):
        self.run_id = uuid.uuid4().hex
        self.request_id = request_id or "unknown"
        self.steps: list[Step] = []
        self.screenshot = None
        self.events: list[dict] = []
        self._changed = threading.Condition()
        self.directory = Path(root or LOG_ROOT) / self.run_id
        self._started = perf_counter()
        self.started_utc = utc_now()
        self._journal_ok = self._write(
            "# Desktop Controller Run\n\n"
            f"- Run ID: `{self.run_id}`\n"
            f"- Request ID: `{self.request_id}`\n"
            f"- Started (UTC): {utc_now()}\n\n"
            f"## Instruction\n\n<pre>{escape(str(instruction))}</pre>\n",
            mode="w",
        )

    @contextmanager
    def step(self, kind):
        step = Step(number=len(self.steps) + 1, kind=kind, screenshot=self.screenshot)
        started = perf_counter()
        self.emit("step_start", number=step.number, kind=kind)
        try:
            yield step
        except Exception as error:
            step.fail(error)
            raise
        finally:
            step.duration_ms = (perf_counter() - started) * 1000
            self.steps.append(step)
            self._record(step)
            self.emit("step_end", number=step.number, kind=kind, status=step.status, label=step.label,
                      confidence=step.confidence, duration_ms=round(step.duration_ms), model=step.model,
                      input_tokens=step.input_tokens, choices=step.choices, metrics=self.metrics())

    def emit(self, type, **data):
        """Publish one event to anyone streaming this run."""
        with self._changed:
            self.events.append({"seq": len(self.events) + 1, "t": round(time(), 3), "type": type, **data})
            self._changed.notify_all()

    def events_after(self, seq, timeout=15):
        """Events after `seq`; waits up to `timeout` seconds when there are none yet."""
        with self._changed:
            if len(self.events) <= seq:
                self._changed.wait(timeout)
            return self.events[seq:]

    def save_screenshot(self, png):
        """Save the desktop image that the next steps are decided on."""
        filename = f"step-{len(self.steps) + 1:03d}.png"
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            (self.directory / filename).write_bytes(png)
            self.screenshot = filename
        except OSError as error:
            self._warn("journal_screenshot_failed", error)

    def history(self, limit=HISTORY_LIMIT):
        """The latest executed actions, waits and human answers, as shown back to the model; older ones are only counted."""
        done = [step.summary() for step in self.steps if step.kind in HISTORY_KINDS]
        if limit is None or len(done) <= limit:
            return done
        return [{"earlier_steps": len(done) - limit}] + done[-limit:]

    def just_executed(self, choice_id):
        """Whether the most recent action step already ran this choice, with no human answer since."""
        for step in reversed(self.steps):
            if step.kind == "execute":
                return step.choice_id == choice_id and step.status in {"ok", "uncertain"}
            if step.kind in {"human", "wait"}:
                return False
        return False

    def metrics(self):
        """Model usage so far: calls, context (tokens), fallbacks, per-model totals and options per step."""
        calls = [step for step in self.steps if step.model]
        by_model = {}
        for step in calls:
            total = by_model.setdefault(step.model, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "seconds": 0.0, "fallbacks": 0})
            total["calls"] += 1
            total["input_tokens"] += step.input_tokens
            total["output_tokens"] += step.output_tokens
            total["seconds"] = round(total["seconds"] + step.duration_ms / 1000, 2)
            total["fallbacks"] += step.fallback
        offered = [step.choices for step in calls if step.choices]
        by_level = {}
        for step in calls:
            total = by_level.setdefault(step.level, {"calls": 0, "seconds": 0.0, "input_tokens": 0, "output_tokens": 0})
            total["calls"] += 1
            total["seconds"] = round(total["seconds"] + step.duration_ms / 1000, 2)
            total["input_tokens"] += step.input_tokens
            total["output_tokens"] += step.output_tokens
        tokens_in, tokens_out = sum(s.input_tokens for s in calls), sum(s.output_tokens for s in calls)
        return {
            "decision_calls": sum(not step.is_llm for step in calls),
            "llm_calls": sum(step.is_llm for step in calls),
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "context_tokens": tokens_in + tokens_out,
            "fallbacks": sum(step.fallback for step in calls),
            "model_seconds": round(sum(step.duration_ms for step in calls) / 1000, 2),
            "action_seconds": round(sum(step.duration_ms for step in self.steps if step.level == "0") / 1000, 2),
            "failed_steps": sum(step.status == "failed" for step in self.steps),
            "human_steps": sum(step.level == "human" for step in self.steps),
            "low_confidence_steps": sum(step.confidence is not None and step.confidence < LOW_CONFIDENCE for step in calls),
            "choices_avg": round(sum(offered) / len(offered), 1) if offered else 0,
            "choices_max": max(offered, default=0),
            "by_model": by_model,
            "by_level": by_level,
        }

    def pause(self, message=None):
        self._write(f"\n## Paused: awaiting human\n\n- Timestamp (UTC): {utc_now()}\n"
                    f"- Question: {one_line(message)}\n")
        logger.info("run_paused request_id=%s run_id=%s steps=%s",
                    self.request_id, self.run_id, len(self.steps))

    def finish(self, status, message=None):
        duration_ms = (perf_counter() - self._started) * 1000
        metrics = self.metrics()
        lines = [
            "\n## Run complete\n",
            f"- Timestamp (UTC): {utc_now()}",
            f"- Outcome: `{one_line(status)}`",
            f"- Total duration: {duration_ms:.1f} ms",
            *[f"- {name}: {value}" for name, value in metrics.items() if name not in NESTED_METRICS],
            *[f"- {model}: {total}" for model, total in metrics["by_model"].items()],
            *[f"- level {level}: {total}" for level, total in metrics["by_level"].items()],
        ]
        if message:
            lines.append(f"- Message: {one_line(message)}")
        self._write("\n".join(lines) + "\n")
        self._write_trace(status, message, duration_ms, metrics)
        logger.info(
            "run_completed request_id=%s run_id=%s status=%s steps=%s duration_ms=%.1f %s",
            self.request_id, self.run_id, status, len(self.steps), duration_ms,
            " ".join(f"{name}={value}" for name, value in metrics.items() if name not in NESTED_METRICS),
        )

    def _write_trace(self, status, message, duration_ms, metrics):
        """trace.json beside run.md: the same run as data (steps, models, tokens, times), for tools and `python -m app.runs`."""
        trace = {"run_id": self.run_id, "request_id": self.request_id, "started_utc": self.started_utc, "status": status,
                 "message": message, "duration_ms": round(duration_ms), "metrics": metrics,
                 "steps": [{**step.summary(), "level": step.level, "model": step.model, "fallback": step.fallback,
                            "input_tokens": step.input_tokens, "output_tokens": step.output_tokens,
                            "duration_ms": round(step.duration_ms), "screenshot": step.screenshot} for step in self.steps]}
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            (self.directory / "trace.json").write_text(json.dumps(trace, indent=1), encoding="utf-8")
        except (OSError, TypeError) as error:
            self._warn("trace_write_failed", error)

    def _record(self, step):
        logger.info(
            "step_completed request_id=%s run_id=%s step=%s kind=%s choice_id=%s "
            "status=%s duration_ms=%.1f model=%s input_tokens=%s fallback=%s",
            self.request_id, self.run_id, step.number, step.kind, step.choice_id,
            step.status, step.duration_ms, step.model, step.input_tokens, step.fallback,
        )
        confidence = "(unavailable)" if step.confidence is None else step.confidence
        lines = [
            f"\n## Step {step.number}: {step.kind}\n",
            f"- Timestamp (UTC): {utc_now()}",
            f"- Choice: `{one_line(step.choice_id) or '(none)'}` — "
            f"{one_line(step.label) or '(unavailable)'}",
            f"- Confidence: `{confidence}`",
            f"- Status: `{step.status}`",
            f"- Duration: {step.duration_ms:.1f} ms",
        ]
        if step.model:
            lines.append(f"- Model: `{step.model}`{' (fallback)' if step.fallback else ''}, "
                         f"tokens in/out: {step.input_tokens}/{step.output_tokens}, options offered: {step.choices}")
        if step.error:
            lines.append(f"- Error: {one_line(step.error)}")
        if step.detail:
            lines.append(f"\n```json\n{step.detail}\n```")
        lines.append(f"\n![Screenshot]({step.screenshot})" if step.screenshot else "")
        self._write("\n".join(lines) + "\n")

    def _write(self, content, mode="a"):
        """Best-effort append; a journal failure must never fail a run."""
        if mode == "a" and not self._journal_ok:
            return False
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            with (self.directory / "run.md").open(mode, encoding="utf-8", newline="\n") as file:
                file.write(content)
            return True
        except OSError as error:
            self._journal_ok = False
            self._warn("journal_write_failed", error)
            return False

    def _warn(self, event, error):
        logger.warning("%s run_id=%s error_type=%s error=%s",
                       event, self.run_id, type(error).__name__, one_line(error))
