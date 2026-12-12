"""Compare planner models on fixed prompts: latency, JSON validity and plan correctness."""
import argparse
import json
from pathlib import Path
from statistics import median

from app.models import DEFAULT_LLM, create_llm
from app.planner import Plan, build_prompt

CALCULATOR = """window "Calculator"
Button "Minimize Calculator"
Button "Close Calculator"
Text "Display is 0"
Button "Clear"
Button "Backspace"
Button "Divide by"
Button "Multiply by"
Button "Minus"
Button "Plus"
Button "Equals"
Button "Zero"
Button "One"
Button "Two"
Button "Three"
Button "Four"
Button "Five"
Button "Six"
Button "Seven"
Button "Eight"
Button "Nine\""""
PAGE = """window "Eval Links Page - Google Chrome"
Edit "Search box" value=""
CheckBox "Subscribe" toggle=off
Hyperlink "First video"
Hyperlink "Second video"
Hyperlink "Third video\""""


def names(plan):
    return [(s.target.name or "").lower() if s.target else "" for s in plan.steps]


def calc_ok(plan):
    wanted = ["two", "plus", "three", "equals"]
    got = [n for n in names(plan) if n in wanted]
    return got == wanted


def link_ok(plan):
    step = plan.steps[0] if plan.steps else None
    hit = step and step.action == "invoke" and step.target and (
        step.target.ordinal == 2 or "second" in (step.target.name or "").lower())
    return bool(hit)


def launch_ok(plan):
    step = plan.steps[0] if plan.steps else None
    return bool(step) and step.action == "launch" and any(name in (step.app or "").lower() for name in ("chrome", "edge", "browser"))


SCENARIOS = {
    "calculator_add": (build_prompt("Compute 2 plus 3 in the calculator", ["Calculator"], {"Calculator": CALCULATOR}), calc_ok),
    "second_link": (build_prompt("Click the second video link on the page", ["Eval Links Page - Google Chrome"],
                                 {"Eval Links Page - Google Chrome": PAGE}), link_ok),
    "open_url": (build_prompt("Open https://example.com in Chrome", [], {}), launch_ok),
}


def run(models, repeats):
    rows = []
    for model in models:
        client = create_llm(model)
        for name, ((system, user), correct) in SCENARIOS.items():
            for attempt in range(repeats):
                row = {"model": model, "scenario": name, "valid": False, "correct": False, "seconds": None}
                try:
                    result = client.ask_json(Plan, system, user)
                    row.update(valid=True, seconds=round(result.seconds, 1), repaired=result.repaired,
                               correct=correct(result.value), tokens_in=result.prompt_tokens,
                               tokens_out=result.output_tokens)
                except Exception as error:
                    row["error"] = f"{type(error).__name__}: {error}"[:200]
                rows.append(row)
                print(f"{model:32} {name:16} valid={row['valid']} correct={row['correct']} {row['seconds']}s", flush=True)
    return rows


def summarize(rows):
    print("\nmodel                            valid  correct  median s")
    for model in dict.fromkeys(r["model"] for r in rows):
        mine = [r for r in rows if r["model"] == model]
        times = [r["seconds"] for r in mine if r["seconds"] is not None]
        print(f"{model:32} {sum(r['valid'] for r in mine):>2}/{len(mine):<3} {sum(r['correct'] for r in mine):>3}/{len(mine):<3}"
              f"  {median(times) if times else '-'}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", nargs="+", default=[DEFAULT_LLM], help="provider:model specs")
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args()
    rows = run(args.models, args.repeats)
    summarize(rows)
    out = Path(__file__).parent / "results" / "planner_bench.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(rows, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
