# Low-Level Design: Windows Desktop Controller

See `hld.md` for the overview. This document covers modules, interfaces, data shapes and flows.

## 1. Module map

```text
app/
  main.py              FastAPI routes; maps errors to HTTP codes
  agent.py             AgentSession, SESSIONS, start_agent / resume_agent, LOOPS by mode
  decision_loop.py     run_decision: decide -> execute -> repeat
  decision_engine.py   decide(), ask_choice(), routing helpers, Decision dataclass
  decision_space.py    controls -> action choices; launch choices; text choices; system choices
  action_executor.py   execute_action: revalidate window/choice, policy, primitive
  plan_loop.py         run_plan: plan -> run steps -> verify -> replan/review
  planner.py           Plan / PlanStep / Check schemas, system prompt, build_prompt
  checks.py            evaluate(check) against the live desktop
  apps.py              allow-list, launch_request, open_target (shared by both paths)
  windows.py observation.py selectors.py primitives.py screen.py policy.py questions.py
  run_journal.py       Run, Step, Markdown journal
  config.py            .env loader, secret()
  models/
    __init__.py        registries, create_llm, create_decider, planner_llm, decider, defaults
    errors.py          ModelError
    http.py            post(): JSON POST, one 429 retry
    llm/               LlmProvider, LlmHandler, OllamaLlm, GroqLlm, GeminiLlm, LLMS
    decision/          DecisionProvider, ChoiceApi, Choice, OllamaDecision, GeminiDecision, DECIDERS
```

## 2. Model layer

Two families with the same shape: an abstract provider, small concrete providers, a registry and a factory. A new backend means one class and one registry entry. Callers depend only on the abstraction, injected through `AgentSession`.

```mermaid
classDiagram
    class DecisionProvider {
        <<abstract>>
        +model
        +max_choices
        +choose(state, images, instructions, criteria) Choice
    }
    class ChoiceApi {
        <<abstract>>
        +choose(...) Choice
        #_send(state, images, questions) dict
    }
    DecisionProvider <|-- ChoiceApi
    ChoiceApi <|-- OllamaDecision
    ChoiceApi <|-- GeminiDecision

    class LlmProvider {
        <<abstract>>
        +model
        +complete(messages, schema, images) Reply
    }
    LlmProvider <|-- OllamaLlm
    LlmProvider <|-- GroqLlm
    LlmProvider <|-- GeminiLlm
    class LlmHandler {
        +provider: LlmProvider
        +ask_json(schema, system, user, images) LlmResult
    }
    LlmHandler o-- LlmProvider
```

### 2.1 Decision providers

`choose(state, images, instructions, criteria) -> Choice(choice, confidence, probabilities, prompt_tokens)`
- `criteria` is `{choice_id: label}`. The result is always a key of `criteria`, otherwise `ModelError`.
- `ChoiceApi` builds `questions = {"next_action": {"type": "choice", instructions, criteria}}`, calls `_send`, and parses `answers.next_action`.

| Provider | Spec | Endpoint | Request | Limit |
|---|---|---|---|---|
| `GeminiDecision` | `gemini:gemini-decision-1` | `POST https://generativelanguage.googleapis.com/v1beta/decisions`, header `x-goog-api-key` | `{"model", "input": [{"type":"text","text": state_json}, {"type":"image","data": b64,"mime_type":"image/png"}], "questions"}` | 255 options |
| `OllamaDecision` | `ollama:d3:2b` | `POST http://localhost:11434/v1/systemone` | `{"model", "state": state_json, "images": [b64], "questions"}` | 26 options |

Response, both: `{"answers": {"next_action": {"choice", "confidence", "probabilities"?}}, "usage"?}`. Gemini adds `usage.total_input_tokens`, and a screenshot is about 1,100 tokens.

### 2.2 LLM providers

`LlmHandler.ask_json(schema, system, user, images=())`: build `[system, user]` messages, call `complete`, validate with the pydantic `schema`. On failure it sends the error back once for a repair, then raises `ModelError`. It returns `LlmResult(value, seconds, prompt_tokens, output_tokens, repaired)`.

| Provider | Spec example | Schema mechanism | Images |
|---|---|---|---|
| `GeminiLlm` | `gemini:gemini-3.5-flash-lite` | `generationConfig.responseJsonSchema` | `inline_data` parts on the first user turn |
| `GroqLlm` | `groq:qwen/qwen3.8-27b` | `response_format.json_schema`; output capped at 800 tokens; a schema rejection's `failed_generation` is handed to the repair | `image_url` data URLs |
| `OllamaLlm` | `ollama:qwen3.5:2b` | `format` = schema, `think: false` | `images` on the user message |

### 2.3 Factories and config

- Spec `provider:model`. A name with an unknown or missing provider prefix means local Ollama (`qwen3.5:2b` is `ollama`, model `qwen3.5:2b`).
- `decider()`: `DECISION_MODEL`, else `gemini:gemini-decision-1`, wrapped in `FallbackDecision` with `DECISION_FALLBACK_MODELS` (default `jev:jev-latest,ollama:d3:2b`); it skips models whose `max_choices` is below the option count and sets `Choice.model` / `Choice.fallback`. `Run.metrics()` sums the steps' `model`, `input_tokens`, `output_tokens`, `fallback`. `planner_llm()`: `PLANNER_MODEL`, else `groq:qwen/qwen3.8-27b`.
- `config.secret(name)` reads `.env` (`gemini_api_key`, `groq_api_key`) without overriding set environment variables.
- `http.post`: 120 s timeout. On 429 it waits `retry-after` (at most 30 s) once. Any other non-2xx raises `requests.HTTPError`.

## 3. Decision path flow

`run_decision(session, max_steps)` loops until a terminal outcome:

1. `decide(instruction, history, run, decider, pinned_window_id)`:
   1. Capture the screenshot, save it to the journal, and encode it at 1280×720.
   2. `get_open_windows()`. With none, or on an error, it returns `awaiting_human`.
   3. The window comes from a pin (the human's answer, or a window just launched), or from `ask_choice("window_selection")` with criteria `window_<id>`, `launch_choices(instruction)` (`launch_<app>` for each allow-listed app, `open_url_<i>` for each URL in the instruction) and `system_human`. A launch choice returns a `Decision` with no window.
   4. `build_action_choices(controls)`. `limit = decider.max_choices - SYSTEM_CHOICE_COUNT`.
   5. **Routing only if `len(actions) > limit`:** `_group_choices(actions, limit)` builds a tree whose branching factor is at most `limit`. `ask_choice("action_routing")` descends it until one group fits. A system choice ends the routing early.
   6. `ask_choice("action_selection")` over actions plus system choices (`system_wait`, `system_human`, `system_complete`).
   7. If the choice `requires_input` (action `type`, offered for controls with the Value pattern), `_select_text` asks `ask_choice("text_selection")` over `text_choices(instruction, max_choices - 1)`: quoted strings first, then every 1-8-word run of the instruction, plus `system_human`. The result goes in `Decision.text`; `system_human` turns the decision into `awaiting_human`.
2. A launch choice runs `apps.open_target(app, url)` as an `execute` step: it reuses an open app, otherwise it starts it and waits for its window, then pins that window for the next decision. `system_complete` ends the run as `completed`, `system_wait` sleeps 2 s, `system_human` asks a question, and the same action twice in a row asks a question.
3. Otherwise `execute_action(window_id, choice_id, expected_window, approved, text)`, where action `type` maps to the `set_value` primitive with `text`. It re-resolves the window, checks its identity, regenerates choices, applies `policy.py` (risky raises `NeedsApprovalError`, which pauses the run with an Approve option), and runs the primitive.
4. `ModelError` or `requests.RequestException` ends the run as `error` with the message.

`ask_choice(run, decider, image, kind, state, instructions, criteria)` wraps one `run.step(kind)`. It sets `choice_id`, `confidence` and `label`, and puts the top-3 probabilities into `step.detail` (journal JSON block).

State sent per call: `instruction`, `previous_actions_and_observations` (journal history), `visible_windows` or `selected_window_and_controls` (public fields only, no handles), and `selection_guidance`.

## 4. Plan path flow

`run_plan`: `_plan()` (one `planner_llm().ask_json(Plan, ...)` call) → `_run_steps()` (primitives, approval pauses, replan after `launch`) → `_verify()` with `checks.evaluate`.
- A failed step or check increments `replans`. Above 3 it asks a human.
- No checks: one review call with `REVIEW_PROMPT`. If that call answers `stuck`, the run completes as "Done, but nothing was verified".
- A first `stuck` before any progress is retried once with a hint.

## 5. Data shapes

- `Decision` (`decision_engine`): `status` (`decided | awaiting_human | invalid_decision`), `choice_id`, `confidence`, `message`, `window` (internal, has the handle; `None` for a launch), `windows` (public), `choices`, `text` (for `type`).
- Choice dict: `id`, `action` (`invoke`, `turn_on`, `turn_off`, `expand`, `collapse`, `select`, `type`, `read`, `scroll_*`, `launch`, system actions), `label`, `requires_input`, plus `control_*`/`window_*` for control actions or `app`/`url` for launches.
- `Plan`: `status` (`continue | done | stuck`), `reason`, `steps[PlanStep(action, window, target, text, on, direction, app, url)]`, `checks[Check(kind, window, target, expected)]`.
- `Step` (journal): `number`, `kind`, `status`, `choice_id`, `confidence`, `label`, `detail`, `error`, `duration_ms`.
- Step kinds: `window_selection`, `action_routing`, `action_selection`, `text_selection`, `plan`, `execute`, `verify`, `wait`, `human`.

## 6. API

| Route | Purpose |
|---|---|
| `GET /windows`, `GET /windows/{id}/controls`, `GET /windows/{id}/decision-space` | Inspect the desktop |
| `POST /decide` | One decision (window + action, plus `text` for typing), no execution; 502 on model errors |
| `POST /execute` `{window_id, choice_id, approved?, text?}` | Run one choice (`text` for a `type` choice); 403 needs approval, 404 unknown window, 409 stale |
| `POST /agent/run` `{instruction, mode: "decision" \| "plan"}` | Start a run (blocks until done or a question) |
| `POST /agent/runs/{id}/respond` `{choice_id?, text?}` | Answer a question and resume |
| `GET /agent/runs`, `GET /agent/runs/{id}` | List runs or get one |

## 7. Errors

| Error | Raised by | Result |
|---|---|---|
| `ModelError` | invalid JSON twice, decision outside criteria, empty model answer | run `error`; `/decide` 502 |
| `requests.HTTPError` | non-2xx after the single 429 retry | run `error`; `/decide` 502 |
| `NeedsApprovalError` | risky control | `awaiting_human` with Approve |
| `StaleExecutionError`, `WindowNotFoundError` | window or choice changed | step `failed`, loop continues; API 409/404 |

## 8. Tests and evals

- `tests/`: unit tests with fakes (`FakeDecider`, `FakeProvider`, fake UIA elements). One payload test per provider. Routing is tested with `max_choices=26`.
- `evals/`: real-desktop tasks (`python -m evals --mode script|plan|decision --all`) and `evals.planner_bench` for LLM planners. They open Calculator and Chrome, so run them one at a time when the machine is free.

## 9. Streaming, pointer actions and metrics

- **Events.** `Run.emit(type, **data)` keeps an ordered, thread-safe event list. Types: `status` (running / awaiting_human / final, with question and metrics), `step_start`, `choices` (option count and a short breakdown for action choices), `step_end` (label, confidence, `duration_ms`, model, tokens, options, metrics so far), `cursor` (x, y, label), `pointer_fallback`.
- **Background runs.** `POST /agent/run` and `/respond` accept `background: true` and return at once; `GET /agent/runs/{id}/events?after=N` streams the events as SSE and ends on a final or `awaiting_human` status. Without `background` they block as before (evals).
- **Console.** Follows the stream (no polling): current step with a local timer, one short line per step, a metrics footer (LLM calls, decision calls by model, context tokens, average options per step). Formatting lives in `app/console/format.py`.
- **Metrics.** `Run.metrics()` adds `context_tokens`, `choices_avg/max` and `by_model {calls, input_tokens, output_tokens, seconds, fallbacks}`; kinds `plan` and `text` are LLM calls, every other model step is a decision call. Models that report no usage (local Ollama) show 0 tokens.
- **Actuators** (`app/actuators.py`): `PatternActuator` (UI Automation patterns) and `PointerActuator` (default, `ACTUATOR=pointer`). The pointer path: control rectangle -> `motion.click_point` (centre of the visible part) -> bring window to front -> hit test (`WindowFromPoint` root must be the target window) -> overlay glide (`app/overlay.py`, click-through, excluded from capture) -> `SendInput` click, `Ctrl+A` plus unicode keystrokes for `type`, Enter for `submit`, wheel for scroll. The user's pointer is restored afterwards. A `PointerError` falls back to the pattern call. Risky controls still stop for approval first.
- **Pattern-less controls.** In decision mode `observe(..., clickable=True)` keeps buttons, links, list/menu/tab items, check/radio boxes, combo boxes and edits that expose no pattern, and `build_action_choices` offers them a `click` choice; value controls also get `submit` (click, then Enter). Both need the pointer actuator.
- **Typing text.** Still chosen by the decision model from phrases of the instruction. If it picks `system_human`, one LLM call (step kind `text`, `TypedText`) proposes the text; failure asks the human.
- **Verified live (12 Dec 2026):** Calculator "12 + 7" (5 pointer clicks, 12 decision calls, no fallback) and typing into Chrome's address bar. Not exercised: the LLM text fallback, a pointer-to-pattern fallback, a window with no UIA patterns, multi-monitor or scaled displays.

## 10. Opening apps like a person (replaces the allow-list)

- `app/apps.py` (hard-coded `CHROME` path, `APPS` allow-list, `launch_request`, `open_target`, URL launching) is gone. Nothing in `app/` starts a program with `subprocess` or `os.startfile`.
- Window selection offers real windows (taskbar and desktop windows are left out via `windows.SHELL_CLASSES`), one `open_app` choice and `system_human`. The guidance says never to pick `system_human` because an app is missing.
- `open_app` triggers a second decision, `app_name_selection`: quoted strings, `COMMON_APP_NAMES` (search words in `decision_space.py`) and phrases of the instruction. If the model picks `system_human`, one LLM call (`APP_SYSTEM`, step kind `text`) infers the name; failure asks the human.
- `app_launcher.open_app(name, actuator, approved)`: click the taskbar Start button through the pointer pipeline (Windows key as fallback), type the name, Enter, wait for a new window whose title contains the name; on failure press Escape. `RISKY_APPS` (cmd, PowerShell, terminal, regedit, services, task manager...) return `blocked` and use the normal approval flow.
- `decision_loop._open_app` pins the new window; two failures for one name ask the human. Plan mode's `launch` calls the same function (`PlanStep.url` removed; the planner opens a browser, then `set_value` the address bar and `submit`).
- Web pages: open a browser app, type the address into its address bar, press Enter (the `type` and `submit` choices). If a browser window is already open the model may use it and so navigate the user's current tab.
- `pointer.bring_to_front` restores a minimized window; `PointerActuator._aim` calls it before reading the control's rectangle.
- Verified live (12 Dec 2026): "Open Paint", "Calculate 12 + 7" and "Open Microsoft Edge and go to https://example.org", all from closed with no question. Not exercised: restoring a minimized window, the LLM app-name fallback, Windows 10, apps whose title lacks their name, a second monitor.

## 11. LLM decisions, answers and failure handling (added after the Store run)

- **Start gate** (`gates.start_gate`, step `start_gate`): the decision model chooses `no_outline` or `llm_outline`. With `llm_outline` one LLM call (`outline`) plans up to 6 steps, kept in `session.outline` and added to every later decision's state; then the decision models execute step by step.
- **Per-step LLM help:** `action_selection` also offers `system_llm` ("too hard for me") while the run has help left (`MAX_LLM_HELPS` = 3, never twice in a row, not after an LLM failure). Chosen: one LLM call (`llm_help`) with the screenshot and the window text returns advice in words, shown to the next 2 decisions as `llm_advice`. The LLM never picks from the options.
- **End gate** (`gates.end_gate`, on `system_complete`): the decision model chooses `answer_none` ("Done."), `answer_yes_no` (a second decision answers Yes / No / could not tell, no LLM) or `answer_llm` (one LLM call, step `answer`, written from the screenshot and the window text). The result is the run's `message`.
- **Low-confidence finish** (< 0.6): the first time the loop adds a note and, if allowed, asks an LLM for advice (`llm_help`), then decides again; a second low-confidence finish asks the human. Step lines show `⚠ low confidence` below 0.5 and `metrics.low_confidence_steps` counts them.
- **Repeated failures:** `session.failures` counts consecutive failures per choice id (cleared by any success); a choice with 2 failures is left out of the offered actions (`Extras.avoid`).
- **Duplicate controls:** choices for controls with the same type, name and automation id get `[n of m]` in the label and an `occurrence`; the executor passes it as the selector ordinal, and `selectors.resolve` counts an ordinal only among the best-scoring name matches.
- **Policy:** `install` and `download` are risky words. A Store button labelled just "Free" or "Get" is not caught by name.
- `LLM_GATES=0` (env) turns the start gate, end gate and LLM help off (tests use it). `Extras` (in `decision_engine`) carries outline, advice, note, avoid and allow_llm_help into `decide()`.
- Verified live (12 Dec 2026): the Store task ended "No" with 0 LLM calls (5 decision calls, the Store was already on the Brave results); "Calculator 12 + 7 in a sentence" chose `system_llm` once and `answer_llm` at the end (2 LLM calls, Groq). Not exercised live: the start gate choosing `llm_outline`, a failing choice being left out, the LLM-unavailable paths (unit tests only).

## 12. Pointing at pixels (boards, canvases, pictures)

**Replaced on 13 Dec 2026 by section 13 (perception). The grid below is gone from the code; this section is kept as history.**

- Some surfaces expose no controls (the chess.com board: 121 UI Automation elements, none inside the board). `system_point` is offered in `action_selection` when the actuator can point (`Actuator.can_point`, pointer actuator only).
- `pointing.choose_point`: a labelled grid is drawn on a fresh screenshot of the window (6x4, then 4x4, then 3x3 inside the chosen cell); the decision model picks a cell each round (`point_selection` steps), stopping at a cell of 90 px or less, on `point_here` (centre is right) or `point_cancel` (back out, becomes a wait). The point is the final cell's centre in screen coordinates (`screen.capture_origin` handles monitors left of or above the main one).
- `decision_loop._click_point`: one `execute` step. A listed control under the point that matches a risky word needs approval (like any action); the overlay cursor glides there (`Actuator.click_at`) and `pointer.click` hit-tests the window; `screen.changed` reports `ok` ("the screen changed") or `uncertain` ("no visible change"). The same point twice in a row asks the human.
- Long runs: `max_steps` (request field and console "Step limit", default 30); the model sees the last 12 history entries plus an "earlier steps" count (`Run.history(limit)`; the API summary keeps all); LLM advice lasts 8 decisions and the help budget is `max(3, max_steps // 10)`; above 60 actions a window's read choices are left out.
- Live result (13 Dec 2026, chess.com vs a 300 bot, own server on 8765): the grid and clicks work end to end; the decision model's cell choices were too imprecise. For "e2 to e4" the e2 pawn was selected, but other clicks landed on e1 and between e3/e4, and low-confidence cell picks (0.1-0.5) repeated. The move was not completed and no game was played.

## 13. Levels and perception (14 Dec 2026)

Four levels, one session. The decision model is the router: it escalates by choosing an option.

| Level | Role | Code |
|---|---|---|
| System 0 | observe, track, act, verify (no model) | `windows.py`, `observation.py`, `screen.py`, `perception` scan, window pin, `policy.py` |
| System 1A | every choice | `decision_engine.ask_choice` and the decision providers |
| System 1B | find the one box that is missing (an LLM with images) | `perception/vlm.py`, step kind `vision_find` |
| System 2 | outline, advice, plan, final answer (an LLM, text only advice) | `gates.py`, `planner.py` |

- **Window pin** (`decision_loop._keep_window`): after an action that worked, the next step reuses the window and skips the window choice, while the same windows stay open (`Extras.pin_windows`). The decision model can still pick `system_window`.
- **Perception** (`app/perception/`): `Perception.scan(png, origin, uia, area)` runs YOLO and OCR, fuses UI Automation controls (a control replaces the YOLO box on the same spot), keeps elements inside the window and reuses the last scene while the area looks unchanged. `resolve(...)` asks the decision model (`ask_choice`, kind `element_selection`) for `m<N>`, `need_vlm` or `not_on_screen`; `need_vlm` calls the vision LLM once (recorded `vision_find`).
- **`system_point`** clicks the chosen box's centre (`_click_point`: the risk policy checks both the control under the point and the box label). **`system_drag`** runs two finds (start, end) and drags between them (`pointer.drag`); two finds on overlapping boxes (a canvas named twice) drag a square across its middle (`_drag_ends`), so an oval is a circle. A find that returns nothing becomes a wait and counts as a failure, so after two misses the option is no longer offered.
- **LLMs**: `FallbackLlm` (like `FallbackDecision`) tries `LLM_FALLBACK_MODELS` when the primary fails; `fast_vision_llm()` asks for no thinking (`reasoning_effort: none`), which gave clean JSON and reported tokens on Groq.
- **Metrics**: `Run.metrics()` adds `by_level` (calls, seconds, tokens), `action_seconds`, `failed_steps`, `human_steps`. Console lines carry `[System 0|1A|1B|2]`.
- **Rate limits**: `models/http.post` retries once only when `retry-after` is 30 s or less.
- **Live result** (14 Dec 2026): "Open Paint and draw a circle on the canvas" ended `completed` and a 399x292 px oval was on the canvas (an ellipse, not a true circle). See `metrics.md`.

## 14. Perception image, drag and failure paths (14 Dec 2026)

### 14.1 Perception, from scan to the saved image

```mermaid
sequenceDiagram
    autonumber
    participant D as decide()
    participant P as Perception
    participant Y as YOLO + OCR
    participant A as ask_choice (1A)
    participant V as find_missing (1B)
    participant R as Run (journal)
    D->>P: scan(png, origin, uia controls, window area)
    alt area unchanged since the last scan
        P-->>D: cached Scene
    else changed
        P->>Y: detect(rgb)
        Y-->>P: boxes, text
        P->>P: fuse, UIA replaces YOLO box, keep inside area
        P-->>D: Scene of numbered elements
    end
    D->>P: resolve(scene, instruction, history, ask, limit, run)
    P->>A: images (plain, numbered), options m1..mN, need_vlm, not_on_screen
    A-->>P: m17 or need_vlm or not_on_screen
    opt need_vlm
        P->>V: images, scene
        V-->>P: box in desktop pixels, recorded as vision_find
        P->>P: scene.add(found), new id, old ids unchanged
    end
    P->>R: save_screenshot(full-size image, all boxes, chosen box green)
    P->>R: step element_marked (label m17 name)
    P-->>D: chosen Element or None
```

### 14.2 Drag and click: from choice to verified effect

```mermaid
flowchart TD
    classDef zero fill:#d9f2e6,stroke:#1b8a5a,color:#0b3d2a
    classDef oneA fill:#dce9ff,stroke:#2f6fdd,color:#0c2a5c
    classDef oneB fill:#fff1cc,stroke:#d19a00,color:#5c4300
    classDef bad fill:#ffe0e0,stroke:#d13f3f,color:#5c1212

    c1[system_drag chosen]:::oneA --> c2[Find start spot on the surface, not a tool]:::oneB
    c2 --> c3[Find end spot on the same surface]:::oneB
    c3 --> c4{Boxes overlap?}:::zero
    c4 -->|yes, one canvas named twice| c5[Square across the middle, 40 percent of the shorter side]:::zero
    c4 -->|no, two real spots| c6[Drag between the two centres]:::zero
    c5 --> c7
    c6 --> c7[Risk check: control under the start and box labels]:::zero
    c7 --> c8[Window to front, else PointerError]:::zero
    c8 --> c9[Press, 20 small moves, release]:::zero
    c9 --> c10{Pixels changed inside the dragged rectangle?}:::zero
    c10 -->|yes| c11[Step ok]:::zero
    c10 -->|no, first try| c9
    c10 -->|no, second try| c12[Step uncertain, failure counted]:::bad
```

### 14.3 Colours of the annotated image

| Mark | Colour | Meaning |
|---|---|---|
| Thin box, pink-red | `MARK_COLOR` (255, 0, 80) | Interactive element |
| Thin box, blue | `TEXT_COLOR` (0, 120, 255) | Text only |
| Thick box, green, 27 percent fill | `CHOSEN_COLOR` (0, 190, 90), fill alpha 70 | The element the step acts on |

Green is the usual "selected" colour and does not appear in the other two. The tag (the id) takes the box colour.

### 14.4 Where the logic lives

| Concern | File and function |
|---|---|
| Draw and highlight | `app/perception/marks.py` `draw_marks`, `_mark` |
| Save and record | `app/perception/perception.py` `_record_choice` |
| Step is System 0 | `app/run_journal.py` `ACTION_KINDS` includes `element_marked` |
| Plain LLM text | `app/gates.py` `_plain`, `OPTION_ID` |
| Unwritten answer | `app/gates.py` `AnswerUnavailable`, `app/decision_loop.py` `run_decision` |
| Unconfirmed completion | `app/decision_loop.py` `_with_unconfirmed` |
| Drag area and retry | `app/decision_loop.py` `_drag_area`, `_click_point`, `MAX_DRAG_TRIES` |
| Square drag | `app/decision_engine.py` `_drag_ends` |
| Focus | `app/pointer.py` `bring_to_front`, `is_front`, `drag` |
