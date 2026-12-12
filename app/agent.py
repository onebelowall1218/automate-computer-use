
import time
import json

from app.decision_engine import decide
from app.action_executor import execute_action


MAX_STEPS = 10
WAIT_SECONDS = 2


def run_agent(hwnd: int, instruction: str):
    history = []

    for step in range(1, MAX_STEPS + 1):

        # 1. Observe and ask d3 to decide.
        result = decide(
            hwnd=hwnd,
            instruction=instruction,
            history=history
        )

        answer = result["decision"]["answers"]["next_action"]
        choice_id = answer.get("choice")

        # 2. Record the model's decision.
        entry = {
            "step": step,
            "choice_id": choice_id,
            "confidence": answer.get("confidence"),
        }
        print(f"Step: {step} - entry: {json.dumps(entry, indent=2, ensure_ascii=False)}")

        if not choice_id:
            entry["status"] = "invalid_decision"
            history.append(entry)

            return {
                "status": "error",
                "reason": "d3 returned no choice",
                "history": history
            }

        # 3. Handle task completion.
        if choice_id == "system_complete":
            entry["status"] = "completed"
            history.append(entry)

            return {
                "status": "completed",
                "history": history
            }

        # 4. Handle wait.
        if choice_id == "system_wait":
            entry["status"] = "waiting"
            history.append(entry)

            time.sleep(WAIT_SECONDS)
            continue

        # 5. Handle human handover.
        if choice_id == "system_human":
            entry["status"] = "awaiting_human"
            history.append(entry)

            return {
                "status": "awaiting_human",
                "message": "Human intervention is required.",
                "history": history
            }

        # 6. Execute an approved action.
        try:
            execution = execute_action(hwnd, choice_id)

            entry["status"] = "executed"
            entry["execution"] = execution

        except Exception as error:
            entry["status"] = "execution_failed"
            entry["error"] = str(error)

        history.append(entry)

        # Verification will be added in M7.
        # The next iteration will observe the UI again.

    return {
        "status": "max_steps_reached",
        "message": "The agent reached its step limit.",
        "history": history
    }
