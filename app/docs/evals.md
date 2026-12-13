# Evals, Primitives and Observation

## Why

The agent needs to be measured before it is changed. `evals/` runs real tasks on this desktop and reports pass or fail, time, and how many model calls were used. In `script` mode it makes **zero** model calls: hand-written scripts drive the primitives, so it measures the foundation without a model in the way. In `plan` and `d3` mode the agent gets a plain-language instruction and the eval checks the outcome itself, independently of what the agent reports.

## Running the evals

```powershell
env\Scripts\python.exe -m evals --list
env\Scripts\python.exe -m evals
env\Scripts\python.exe -m evals --task calculator_add
env\Scripts\python.exe -m evals --mode plan
env\Scripts\python.exe -m evals --mode d3 --timeout 240
```

By default only the three quick tasks run (about a minute in plan mode); add `--all` for all six.

`--mode script` (default) runs the hand-written solutions. `--mode plan` and `--mode d3` run the agent on each task's instruction, with `--timeout` seconds per task and `--planner-model` to pick the plan-mode model. Results are saved as `evals/results/<timestamp>-<mode>.json`, with model calls, model seconds and per-step detail. Agent modes open real windows and may open a Chrome window in your own profile (`chrome_open_page`); the eval closes the windows it adopts.

Tasks open real Calculator and Chrome windows (Chrome uses a throwaway profile and a local test page) and close what they opened. Run them while you are not using the machine. Results are written to `evals/results/<timestamp>.json`.

### Notepad tasks are opt-in

```powershell
env\Scripts\python.exe -m evals --include-notepad
```

Windows 11 Notepad restores its previous session and keeps unsaved tabs. Automating it can disturb your tabs, and eval files can linger in the session. The Notepad tasks only run when asked for, and refuse to start if a Notepad window is already open.

## Layers

| Module | Role |
|---|---|
| `app/observation.py` | `observe(hwnd)` returns a compact `Snapshot` of visible, named, actionable controls. `render` gives a one-line-per-control text form, `diff` compares two snapshots. |
| `app/selectors.py` | `Selector(name, control_type, automation_id, ordinal)` and `resolve`: exact id, then exact name, then fuzzy. Reports ambiguity instead of guessing. |
| `app/primitives.py` | `invoke`, `set_toggle`, `select`, `expand`, `collapse`, `set_value`, `read`, `scroll`, plus `launch` and `wait_for`. Each checks preconditions, acts through UI Automation patterns, then verifies. |
| `app/policy.py` | Controls that look risky (Delete, Close, Pay, Send, Sign out, and similar) are blocked until a human approves. |

Every primitive returns an `Outcome` with a status:

- `ok`: the effect was confirmed.
- `uncertain`: the action ran, but nothing could be checked. `invoke` returns this when nothing visibly changed.
- `failed`: the target was missing, ambiguous, disabled, or the effect did not happen.
- `blocked`: the policy needs a human.

Primitives act through UI Automation patterns, so they do not move the mouse or type keys, and do not steal focus.

## How the agent uses them

The d3 loop observes the chosen window with `observe`, builds choices from it (`app/decision_space.py`), and `execute_action` runs the choice through the primitives. Toggles are `turn_on` and `turn_off`, so repeating one is harmless. When the policy blocks an action, the run pauses with an **Approve this action** option. Approving lets that one action run.

Actions that need typed text (`set_value`) are not offered to d3, because it can only pick from a list. They are available to scripts and to a future planner.

## Measured speed

UI Automation discovery cost about 2.6 ms per element with the old full probe: Notepad about 0.3 s, VS Code (449 controls) 1.3 s, Claude (830 controls) 2.2 s. The compact observation probes only visible, named controls, and a typical window takes 0.1 to 0.2 s (Notepad 38 controls in 206 ms, Calculator 40 in 142 ms). The slow part of an agent step is the model call, not discovery.

## Adding a task

Add a function to `evals/tasks.py` that uses the `Env` helper (`launch`, `act`, `state_of`, `find_window`, `expect`) and register it in `TASKS`. Raise `TaskFailed` or call `env.expect` to fail.

## Plan mode

`plan` mode (`app/plan_loop.py`) replaces "rank one action per step with a screenshot" with plan, act, verify:

1. One text-only call (`app/llm.py`, Ollama `/api/chat` with a JSON schema, no image) turns the instruction, the open window titles and a compact observation into a short list of typed steps plus checks.
2. Code runs the steps through the primitives (`app/primitives.py`). A failed step or a failed check triggers a replan with the failure as evidence, at most 3 times, then the run asks a human. After a `launch` the loop replans, because the new window was not visible when the plan was made.
3. Code evaluates the checks (`app/checks.py`). The run completes as "Verified N check(s)", or as "Done, but nothing was verified" when the planner offered no checks.

Every plan call, execution and check is its own numbered step (`plan`, `execute`, `verify`). Launching is limited to apps in `app/apps.py` and `http`, `https` and `file` URLs. Risky controls still pause for approval, and the run resumes with the remaining steps.

Start it with `POST /agent/run {"instruction": "...", "mode": "plan"}`. The default mode is still `d3`.

### Planner model bake-off

Evaluation uses models of 3B parameters or fewer. `python -m evals.planner_bench` sends three fixed prompts (calculator, link click, open URL) to each candidate, 3 repeats, and records JSON validity, plan correctness and latency:

| Model | Valid | Correct | Median |
|---|---|---|---|
| qwen3.5:2b | 9/9 | 9/9 | 5.4 s |
| openbmb/minicpm5 (1.1B) | 9/9 | 0/9 | 2.8 s |

`qwen3.5:2b` is the default (`PLANNER_MODEL`). An earlier round with larger models (gemma4:e2b 5B, gemma4:e4b 8B, ornith 9B) is dropped from the bench. Prompt wording matters a lot for a 2B model: its first prompt scored 2/6, and the validators in `app/planner.py` (checkbox must use `set_toggle`, `launch` needs an app or URL, `state_is` values are a fixed set) exist because it repeats those mistakes.

When a plan finishes with no checks, the loop makes one review call with the updated screen: the model proves the goal with a check or gives the missing steps. This catches dropped steps (a 2B model sometimes omits Equals).

### Measured results (6 default tasks, this machine)

| Mode | Passed | Median per task | Model calls per task |
|---|---|---|---|
| script (no model) | 6/6 | 3.1 s | 0 |
| plan, `qwen3.5:2b` | 6/6, three runs in a row (before the review call: 4/6, 5/6, 5/6) | 17 s | 2.0 |
| d3 (`d3:2b`), 240 s limit | 1/6 | 139 s | 7.0 |

Plan mode was tuned against these same six tasks over several runs, so the numbers are optimistic for tasks it has not seen. The prompt examples are close to some eval tasks. Treat 6/6 as "the design works", not a general success rate.

The d3 numbers come from a run in which the harness cancels timed-out agents. Two earlier d3 runs were discarded because a timed-out agent kept acting on the desktop during the next task.

### Live API check

With Calculator open, `mode: plan` completed "Compute 2 plus 3" with a verified check (it needed one replan after the 2B model reordered presses), and "Click the Close Calculator button" paused with an **Approve this action** question and left Calculator open.

### Known gaps

- The window the planner observes is chosen by title (a whole title named in the instruction beats shared words). With several similar windows it can still pick the wrong one; the run then fails or asks rather than acting on the wrong window.
- A 2B planner is inconsistent on multi-step plans. Replans and the review call recover most cases at the cost of extra calls.
- The planner's checks are only as good as its predictions. With no check after review, the run says "Done, but nothing was verified."
- No keyboard or mouse fallback, so apps that expose no UI Automation patterns cannot be driven.
