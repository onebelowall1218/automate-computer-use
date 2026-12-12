import logging
import time
from time import perf_counter

from app.action_executor import execute_action
from app.decision_engine import decide
from app.run_journal import RunJournal


logger = logging.getLogger(__name__)

MAX_STEPS = 10
WAIT_SECONDS = 2


def _choice_details(result, choice_id):
    choice = next(
        (item for item in result.get("choices", []) if item.get("id") == choice_id),
        None,
    )
    return choice.get("label") if choice else None


def _record_step(
    journal,
    request_id,
    entry,
    choice_label,
    decision_ms,
    step_started,
    action_ms=None,
    wait_ms=None,
):
    step_ms = (perf_counter() - step_started) * 1000
    journal_entry = dict(entry)
    journal_entry["choice_label"] = choice_label
    journal.append_step(
        journal_entry,
        decision_ms=decision_ms,
        action_ms=action_ms,
        wait_ms=wait_ms,
        step_ms=step_ms,
    )
    logger.info(
        "agent_step_completed request_id=%s run_id=%s step=%s choice_id=%s "
        "choice_label=%r status=%s decision_ms=%.1f action_ms=%s wait_ms=%s "
        "step_ms=%.1f screenshot=%s",
        request_id or "unknown",
        journal.run_id,
        entry.get("step"),
        entry.get("choice_id"),
        choice_label,
        entry.get("status"),
        decision_ms,
        f"{action_ms:.1f}" if action_ms is not None else "n/a",
        f"{wait_ms:.1f}" if wait_ms is not None else "n/a",
        step_ms,
        journal.screenshot_filename(entry.get("step")) or "unavailable",
    )


def run_agent(hwnd: int, instruction: str, request_id=None):
    history = []
    journal = RunJournal(instruction, request_id=request_id)
    run_started = perf_counter()
    run_status = "failed"
    logger.info(
        "agent_run_started request_id=%s run_id=%s hwnd=%s",
        request_id or "unknown",
        journal.run_id,
        hwnd,
    )

    try:
        for step in range(1, MAX_STEPS + 1):
            step_started = perf_counter()
            logger.info(
                "agent_step_started request_id=%s run_id=%s step=%s",
                request_id or "unknown",
                journal.run_id,
                step,
            )

            decision_started = perf_counter()
            try:
                result = decide(
                    hwnd=hwnd,
                    instruction=instruction,
                    history=history,
                    journal=journal,
                    step=step,
                )
            except Exception as error:
                decision_ms = (perf_counter() - decision_started) * 1000
                failed_entry = {
                    "step": step,
                    "choice_id": None,
                    "status": "decision_failed",
                    "error": str(error),
                }
                _record_step(
                    journal, request_id, failed_entry, None, decision_ms, step_started
                )
                raise
            decision_ms = (perf_counter() - decision_started) * 1000

            try:
                answer = result["decision"]["answers"]["next_action"]
                choice_id = answer.get("choice")
                confidence = answer.get("confidence")
            except (KeyError, TypeError) as error:
                failed_entry = {
                    "step": step,
                    "choice_id": None,
                    "status": "decision_failed",
                    "error": str(error),
                }
                _record_step(
                    journal, request_id, failed_entry, None, decision_ms, step_started
                )
                raise

            choice_label = _choice_details(result, choice_id)
            entry = {
                "step": step,
                "choice_id": choice_id,
                "confidence": confidence,
            }

            logger.info(
                "agent_decision_selected request_id=%s run_id=%s step=%s "
                "choice_id=%s choice_label=%s confidence=%s",
                request_id or "unknown",
                journal.run_id,
                step,
                choice_id,
                choice_label or "(unavailable)",
                confidence,
            )

            if not choice_id:
                entry["status"] = "invalid_decision"
                history.append(entry)
                _record_step(
                    journal, request_id, entry, choice_label, decision_ms, step_started
                )
                run_status = "error"
                return {
                    "status": "error",
                    "reason": "d3 returned no choice",
                    "history": history,
                }

            if choice_id == "system_complete":
                entry["status"] = "completed"
                history.append(entry)
                _record_step(
                    journal, request_id, entry, choice_label, decision_ms, step_started
                )
                run_status = "completed"
                return {"status": "completed", "history": history}

            if choice_id == "system_wait":
                entry["status"] = "waiting"
                wait_started = perf_counter()
                time.sleep(WAIT_SECONDS)
                wait_ms = (perf_counter() - wait_started) * 1000
                history.append(entry)
                _record_step(
                    journal,
                    request_id,
                    entry,
                    choice_label,
                    decision_ms,
                    step_started,
                    wait_ms=wait_ms,
                )
                continue

            if choice_id == "system_human":
                entry["status"] = "awaiting_human"
                history.append(entry)
                _record_step(
                    journal, request_id, entry, choice_label, decision_ms, step_started
                )
                run_status = "awaiting_human"
                return {
                    "status": "awaiting_human",
                    "message": "Human intervention is required.",
                    "history": history,
                }

            action_started = perf_counter()
            try:
                execution = execute_action(
                    hwnd,
                    choice_id,
                    request_id=request_id,
                    run_id=journal.run_id,
                    step=step,
                )
                entry["status"] = "executed"
                entry["execution"] = execution
            except Exception as error:
                entry["status"] = "execution_failed"
                entry["error"] = str(error)
            action_ms = (perf_counter() - action_started) * 1000

            history.append(entry)
            _record_step(
                journal,
                request_id,
                entry,
                choice_label,
                decision_ms,
                step_started,
                action_ms=action_ms,
            )

        run_status = "max_steps_reached"
        return {
            "status": "max_steps_reached",
            "message": "The agent reached its step limit.",
            "history": history,
        }
    finally:
        duration_ms = (perf_counter() - run_started) * 1000
        journal.finish(run_status, duration_ms)
        logger.info(
            "agent_run_completed request_id=%s run_id=%s status=%s duration_ms=%.1f",
            request_id or "unknown",
            journal.run_id,
            run_status,
            duration_ms,
        )
