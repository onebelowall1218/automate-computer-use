# Usage Guide

How to set up models, run the agent, and answer it when it needs a human.

## 1. Models and keys

Put the API keys in `.env` at the project root (it is gitignored):

```
groq_api_key=...
gemini_api_key=...
```

Every model must accept images. The decision path always uses a **decision model** (picks one option from a list); the plan path uses an LLM that returns schema JSON. To change either, set a `provider:model` spec in `.env` or the environment:

| Variable | Used by | Default |
|---|---|---|
| `DECISION_MODEL` | decision mode, `POST /decide` | `gemini:gemini-decision-1` |
| `DECISION_FALLBACK_MODELS` | decision mode | `jev:jev-latest,ollama:d3:2b` (comma-separated, tried in order; empty disables) |
| `PLANNER_MODEL` | plan mode, start gate outline, LLM advice, final answer | `groq:qwen/qwen3.8-27b` |
| `FAST_VISION_MODEL` | finds the one element that has no box on a screenshot (an LLM that accepts images) | `PLANNER_MODEL` |
| `LLM_FALLBACK_MODELS` | every LLM above (comma-separated, tried in order when the LLM fails; empty disables) | `gemini:gemini-3.5-flash-lite` |

Decision providers: `gemini:` (Gemini decisions API, up to 255 options), `jev:` (Jev, 255 options, key `jev_api_key`) and `ollama:` (local `/v1/systemone`, e.g. `ollama:d3:2b`, 26 options). LLM providers: `gemini:`, `groq:`, `ollama:`. A bare name such as `qwen3.5:2b` means local Ollama.

When the primary decision model fails (for example a free-tier rate limit), the fallbacks are tried in order. The log shows `decision_fallback failed=...` and `decision_fallback_used model=...`; a model with fewer options than the question needs is skipped. LLMs fall back the same way (`llm_fallback failed=...`; the step shows the model that really answered). Usage: each step log line carries `model`, `input_tokens` and `fallback`; `run_completed`, the run response (`metrics`) and `run.md` list decision/LLM calls, tokens and fallbacks; `GET /metrics` totals them since the server started.

A window with more actions than one decision can hold is routed first: the decision model picks a group of actions, then the action. With Gemini this only happens above about 250 actions.

Planner (LLM) comparison:

Measured on this machine (12 Dec 2026, `evals.planner_bench`, 3 prompts):

| Model | Correct | Median | Notes |
|---|---|---|---|
| `gemini:gemini-3.5-flash-lite` | 3/3 | 1.6 s | Default. Plan eval 6/6, median 6.4 s. |
| `gemini:gemini-3.8-flash` | 2/3 | 16 s | One 503 (overloaded). Slower. |
| `groq:qwen/qwen3.8-27b` | 1/3 | 1.2 s | Accepts images, but plans missed their targets and one reply was invalid JSON. The free tier caps output at 1000 tokens a minute, so runs stall on rate limits. |
| `groq:openai/gpt-oss-20b` | 3/3 | 1.1 s | Text only, so it does not meet the images rule. |

Free tiers are rate limited. On a 429 the client waits once when `retry-after` is 30 s or less, then fails the call; a longer limit (a daily quota, for example Groq's 200,000 tokens a day for `qwen/qwen3.8-27b`, where each image counts about 2,048 tokens) fails at once and the next fallback model answers.

## 1b. Screen perception (boxes on a screen with no controls)

When the decision model chooses `system_point` or `system_drag`, the window is scanned locally (YOLO + OCR, no API call): numbered boxes are drawn on the screenshot, and the decision model picks a box, or `need_vlm` (an LLM that accepts images finds the one missing element), or `not_on_screen`. Needs `torch`, `ultralytics`, `rapidocr` and `onnxruntime` in `env\` (all in the root `requirements.txt`; the YOLO checkpoint downloads on first use and is AGPL-3.0). A scan takes about 3 s warm and about 11 s the first time (model loading). Latency per step is in `metrics.md`.

## 2. Start the API

```powershell
env\Scripts\python.exe -m uvicorn app.main:app
```

## 3. Start the side console

```powershell
env\Scripts\python.exe -m app.console
```

The console is a small always-on-top window in the bottom-right corner. It is built so it does not interfere with the agent:

- It has no taskbar entry.
- It is excluded from screenshots, so the model never sees it.
- It is excluded from the window list, so it can never be chosen as a target.
- After you answer, focus returns to the window you were using before.

Use `--api-url http://host:port` if the API is not on `127.0.0.1:8000`.

## 4. Run a task

Type the instruction in the console and press Start, or call the API. `mode` is `decision` (default) or `plan`:

```powershell
curl.exe -X POST http://127.0.0.1:8000/agent/run -H "Content-Type: application/json" -d "{\"instruction\": \"Compute 2 plus 3 in the calculator\", \"mode\": \"plan\"}"
```

- `plan`: one model call plans several steps, code runs them, and success checks decide whether the task is done. Usually one or two model calls. The final `message` says "Verified N check(s)" or "Done, but nothing was verified".
- `decision`: the decision model picks one action at a time from a screenshot and a choice list. It can only answer with a choice it was offered. It opens a missing app or a URL named in the instruction, and types text by choosing a phrase from the instruction (quote the text to make it obvious, e.g. `Type "red shoes" into the search box`).

The call blocks until the run finishes or needs a human.

## 5. Answer a question

When the status is `awaiting_human`, the response has a `run_id` and a `question`:

```json
{
  "run_id": "…",
  "status": "awaiting_human",
  "question": {
    "prompt": "I need clarification before continuing. …",
    "options": [
      {"id": "win_4313c50f3596ef8b", "label": "Notepad"},
      {"id": "stop", "label": "Stop task"}
    ]
  }
}
```

The console shows runs awaiting a human automatically, including ones started with curl. Click an option, or type text and press Send. Without the console, answer through the API with `choice_id`, `text`, or both:

```powershell
curl.exe -X POST http://127.0.0.1:8000/agent/runs/<run_id>/respond -H "Content-Type: application/json" -d "{\"choice_id\": \"win_4313c50f3596ef8b\", \"text\": \"use this one\"}"
```

| Answer | Effect |
|---|---|
| A window id | That window is used (for the rest of the run in plan mode). |
| `approve` | Runs the risky action that was blocked (Close, Delete, Send and similar), then continues. |
| `continue` | Resumes after a pause that isn't about a window. |
| `stop` | Ends the run as `cancelled`. |
| `text` | Recorded as a `human` step and shown to the model. |

The respond call also blocks until the next result.

## 6. Inspect runs

- `GET /agent/runs` lists all runs with their status and pending question.
- `GET /agent/runs/{run_id}` returns one run with its history.
- `logs/runs/<run_id>/run.md` is the journal: one section per step (model call, execution, check, wait, human answer) and the screenshot it was decided on.
- After a perception step (`system_point` or `system_drag`) the journal also holds an `element_marked` step whose image shows every detected box (pink-red controls, blue text) and the chosen one in green, so you can see what the agent aimed at.

## Statuses

| Status | Meaning |
|---|---|
| `awaiting_human` | Paused with a question. Answer it to continue. |
| `completed` | Plan mode: checks passed, or "nothing was verified". Decision mode: the model said the task is complete (not verified). When the last action showed no confirmed effect, the message says to check the screen. |
| `cancelled` | Stopped by the user. |
| `max_steps_reached` | 30 steps used. |
| `error` | The model call failed (network, rate limit, invalid JSON twice) or the decision model returned an unavailable choice. The task needs a written answer and no LLM could write it. |

## Testing policy

Tests cost model calls and move the real pointer, so keep them small:

- Unit tests (`env\Scripts\python.exe -m unittest discover -s tests -t .`) use fakes: no network, no pointer.
- One live end-to-end check per change, on port 8765 (never the 8000 server): `Open Paint and draw a circle on the canvas`. Verify the result on screen, not from the status.
- Wider live evals (below) only when asked.

## Evals

They open real Calculator and Chrome windows, so run them when you are not using the machine, one at a time:

```powershell
env\Scripts\python.exe -m evals --mode plan --all --timeout 240
```

```powershell
env\Scripts\python.exe -m evals --mode decision --all --timeout 240
```

```powershell
env\Scripts\python.exe -m evals.planner_bench --models gemini:gemini-3.5-flash-lite groq:qwen/qwen3.8-27b
```

Add `--model provider:model` to `evals` to override the default for that run. Each bench prompt is one model call per model, so keep `--repeats` at 1 on free tiers.

## Limits

- Runs are kept in memory and are lost when the API restarts.
- Plan mode sends the model a text observation of the controls, not the screenshot; decision mode sends the screenshot.
- Decision mode can only type text that appears in the instruction.
