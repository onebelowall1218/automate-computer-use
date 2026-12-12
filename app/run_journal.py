from datetime import datetime, timezone
from html import escape
import logging
from pathlib import Path
import threading
import uuid


logger = logging.getLogger(__name__)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def _one_line(value):
    if value is None:
        return ""
    return " ".join(str(value).split())


class RunJournal:
    """Best-effort Markdown journal and screenshots for one decision run."""

    def __init__(self, instruction, request_id=None, run_id=None, root=None):
        self.run_id = run_id or uuid.uuid4().hex
        self.request_id = request_id or "unknown"
        self.started_at = utc_now()
        project_root = Path(__file__).resolve().parent.parent
        self.directory = Path(root) / self.run_id if root else (
            project_root / "logs" / "runs" / self.run_id
        )
        self.path = self.directory / "run.md"
        self._lock = threading.Lock()
        self._screenshots = {}
        self._available = False

        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                "# Desktop Controller Run\n\n"
                f"- Run ID: `{self.run_id}`\n"
                f"- Request ID: `{self.request_id}`\n"
                f"- Started (UTC): {self.started_at}\n\n"
                "## Instruction\n\n"
                f"<pre>{escape(str(instruction))}</pre>\n",
                encoding="utf-8",
            )
            self._available = True
        except OSError as error:
            logger.warning(
                "journal_create_failed run_id=%s error_type=%s error=%s",
                self.run_id,
                type(error).__name__,
                _one_line(error),
            )

    def save_screenshot(self, step, image_bytes):
        filename = "decision.png" if step is None else f"step-{step:03d}.png"
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            (self.directory / filename).write_bytes(image_bytes)
            with self._lock:
                self._screenshots[step] = filename
            return filename
        except OSError as error:
            logger.warning(
                "journal_screenshot_failed run_id=%s step=%s error_type=%s error=%s",
                self.run_id,
                step,
                type(error).__name__,
                _one_line(error),
            )
            return None

    def screenshot_link(self, step):
        filename = self.screenshot_filename(step)
        return f"![Decision screenshot]({filename})" if filename else "Screenshot unavailable."

    def screenshot_filename(self, step):
        with self._lock:
            return self._screenshots.get(step)

    def append_step(self, entry, decision_ms, step_ms, action_ms=None, wait_ms=None):
        step = entry.get("step", "?")
        choice_id = entry.get("choice_id") or "(none)"
        choice_label = entry.get("choice_label") or "(unavailable)"
        confidence = entry.get("confidence")
        confidence = "(unavailable)" if confidence is None else confidence
        follow_up = []
        if action_ms is not None:
            follow_up.append(f"Action time: {action_ms:.1f} ms")
        if wait_ms is not None:
            follow_up.append(f"Wait time: {wait_ms:.1f} ms")
        if not follow_up:
            follow_up.append("Action/wait time: n/a")

        lines = [
            f"## Step {step}",
            "",
            f"- Timestamp (UTC): {utc_now()}",
            f"- Choice: `{_one_line(choice_id)}` — {_one_line(choice_label)}",
            f"- Confidence: `{_one_line(confidence)}`",
            f"- Outcome: `{_one_line(entry.get('status'))}`",
            f"- Decision time: {decision_ms:.1f} ms",
            f"- Step time: {step_ms:.1f} ms",
            *[f"- {value}" for value in follow_up],
        ]
        if entry.get("error"):
            lines.append(f"- Error: {_one_line(entry['error'])}")
        lines.extend(["", self.screenshot_link(step), ""])
        self._append("\n".join(lines))

    def append_decision(self, entry, decision_ms):
        self.append_step(entry, decision_ms, step_ms=decision_ms)

    def finish(self, status, duration_ms):
        self._append(
            "\n## Run complete\n\n"
            f"- Timestamp (UTC): {utc_now()}\n"
            f"- Outcome: `{_one_line(status)}`\n"
            f"- Total duration: {duration_ms:.1f} ms\n"
        )

    def _append(self, content):
        if not self._available:
            return
        try:
            with self._lock:
                with self.path.open("a", encoding="utf-8", newline="\n") as journal:
                    journal.write(content)
        except OSError as error:
            self._available = False
            logger.warning(
                "journal_append_failed run_id=%s error_type=%s error=%s",
                self.run_id,
                type(error).__name__,
                _one_line(error),
            )
