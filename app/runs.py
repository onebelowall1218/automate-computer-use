"""Look at saved runs: python -m app.runs list | show <id> | clean --keep N.  A run is a folder in logs/runs with run.md and trace.json."""
import argparse
import json
import shutil
import sys

from app.run_journal import LOG_ROOT


def load_traces(root=LOG_ROOT):
    """Every readable trace.json under `root`, newest first."""
    traces = []
    for path in sorted(root.glob("*/trace.json"), key=lambda p: p.stat().st_mtime, reverse=True) if root.exists() else []:
        try:
            traces.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return traces


def find_trace(prefix, root=LOG_ROOT):
    matches = [trace for trace in load_traces(root) if trace["run_id"].startswith(prefix)]
    if len(matches) != 1:
        raise SystemExit(f"{len(matches)} runs start with {prefix!r}" if matches else f"no run starts with {prefix!r}")
    return matches[0]


def list_line(trace):
    metrics = trace["metrics"]
    return (f"{trace['run_id'][:8]}  {trace['started_utc'][:19]}  {trace['status']:<10} {trace['duration_ms'] / 1000:6.1f}s  "
            f"{len(trace['steps']):3} steps  {metrics['context_tokens']:>7} tokens")


def show(trace):
    metrics = trace["metrics"]
    lines = [f"Run {trace['run_id']}  {trace['status']}  {trace['duration_ms'] / 1000:.1f}s", f"Message: {trace['message']}", ""]
    for step in trace["steps"]:
        model = f"  [{step['model']}, {step['input_tokens']} in]" if step["model"] else ""
        lines.append(f"{step['step']:>3} L{step['level']:<5} {step['kind']:<17} {step['status']:<9} {step['duration_ms']:>6} ms  {step['label'] or ''}{model}")
    lines += ["", f"Decision calls {metrics['decision_calls']}, LLM calls {metrics['llm_calls']}, tokens {metrics['context_tokens']}, "
              f"fallbacks {metrics['fallbacks']}, failed steps {metrics['failed_steps']}"]
    return "\n".join(lines)


def clean(keep, root=LOG_ROOT):
    """Delete all but the newest `keep` run folders; returns how many were removed."""
    folders = sorted((p for p in root.glob("*") if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True) if root.exists() else []
    for folder in folders[keep:]:
        shutil.rmtree(folder, ignore_errors=True)
    return max(0, len(folders) - keep)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m app.runs", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    commands.add_parser("show").add_argument("run_id", help="run id or its first characters")
    commands.add_parser("clean").add_argument("--keep", type=int, default=50)
    args = parser.parse_args(argv)
    if args.command == "list":
        print("\n".join(list_line(trace) for trace in load_traces()) or "no runs yet")
    elif args.command == "show":
        print(show(find_trace(args.run_id)))
    else:
        print(f"removed {clean(args.keep)} old runs")


if __name__ == "__main__":
    sys.exit(main())
