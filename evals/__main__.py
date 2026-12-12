import argparse

from evals.runner import run_all
from evals.tasks import TASKS


def main():
    parser = argparse.ArgumentParser(description="Run the desktop task evals (opens real apps).")
    parser.add_argument("--task", action="append", help="task id to run; repeatable")
    parser.add_argument("--include-notepad", action="store_true",
                        help="also run Notepad tasks; Notepad restores sessions, so unsaved tabs may be disturbed")
    parser.add_argument("--mode", choices=["script", "plan", "decision"], default="script",
                        help="script: hand-written primitives; plan or decision: the agent solves the instruction")
    parser.add_argument("--timeout", type=int, default=300, help="seconds per task in agent modes")
    parser.add_argument("--model", help="provider:model for the agent, e.g. gemini:gemini-decision-1 (default from .env)")
    parser.add_argument("--all", action="store_true", help="run every non-Notepad task, not just the quick three")
    parser.add_argument("--list", action="store_true", help="list task ids and exit")
    args = parser.parse_args()

    if args.list:
        for task in TASKS:
            print(f"{task.id:28} {task.description}")
        return
    selected = [
        task for task in TASKS
        if (task.id in args.task if args.task else args.include_notepad or (task.quick if not args.all else not task.opt_in))
    ]
    run_all(selected, args.mode, args.timeout, args.model)


if __name__ == "__main__":
    main()
