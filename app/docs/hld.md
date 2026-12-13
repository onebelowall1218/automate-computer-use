# High-Level Design: Windows Desktop Controller

## 1. Purpose

Carry out a natural-language instruction on a Windows desktop ("Compute 6 times 7 in the calculator", "Turn on the Subscribe checkbox") through UI Automation, with every step recorded, risky actions approved by a human, and a human asked whenever the target is unclear.

Non-goals: raw mouse/keyboard control, OCR, acting on behalf of the user in sensitive apps, multi-user or remote operation.

## 2. System context

```mermaid
flowchart LR
    U["User"] -->|instruction / answers| API["FastAPI app"]
    C["Side console (Tkinter)"] -->|same HTTP API| API
    API --> AG["Agent session"]
    AG -->|UI Automation| D["Windows desktop apps"]
    AG -->|screenshot| D
    AG -->|choose one option| DM["Decision model service<br/>Gemini decisions / local Ollama"]
    AG -->|plan as JSON| LM["LLM service<br/>Gemini / Groq / Ollama"]
    AG --> J["Run journal<br/>logs/runs/&lt;id&gt;/run.md"]
```

## 3. Principles

- **Decision models decide.** The default path asks a decision model to pick one option from a generated list. It never writes free text or invents an id, and the service rejects any answer outside the offered list.
- **Route only when the task is complex.** A window whose actions fit into one question (255 options for Gemini) is decided in one call. Only larger windows are narrowed first by groups, and the decision model picks the group too.
- **Code acts, the model chooses.** Every action runs through allow-listed primitives that re-check the window and control before acting and report `ok | uncertain | failed | blocked`.
- **A human stays in the loop.** Ambiguous targets, repeated actions and risky controls (Close, Delete, Send, Pay…) pause the run with a question.
- **Providers are swappable.** Model services sit behind two small interfaces (decision and LLM), chosen by a `provider:model` spec.

## 4. Components

| Component | Responsibility |
|---|---|
| API (`main.py`) | HTTP routes: windows, controls, decide, execute, agent runs, answers |
| Agent session (`agent.py`) | One pausable run: mode, history, approvals, answers |
| Decision path (`decision_loop.py`, `decision_engine.py`, `decision_space.py`, `action_executor.py`) | Screenshot, window choice, optional routing, action choice, execution |
| Plan path (`plan_loop.py`, `planner.py`, `checks.py`) | One LLM plan of several steps, run them, verify with code checks |
| Desktop layer (`windows.py`, `observation.py`, `selectors.py`, `primitives.py`, `screen.py`) | Discover windows and controls, find a control, act and verify, capture the screen |
| Safety (`policy.py`, `questions.py`) | Risky-name policy and the questions a human answers |
| Models (`app/models/`) | Decision providers, LLM providers, shared HTTP and errors |
| Perception (`perception/`) | Local YOLO + OCR boxes on a screen with no controls; the decision model picks a box, a vision LLM finds a missing one |
| Journal (`run_journal.py`) | Numbered, timed steps written as Markdown with screenshots |
| Console (`console/`) | Always-on-top answer window, hidden from screenshots and window lists |

## 5. Modes

### Decision path (default, `mode: "decision"`)

```mermaid
flowchart TD
    S["Screenshot + window list"] --> W["Decision: which window?<br/>(or open a missing app / URL)"]
    W -->|unclear| H["Ask a human"]
    W -->|open| O["Launch, pin its window"] --> S
    W --> A["Generate action choices for that window"]
    A --> R{"More actions than one<br/>question can hold?"}
    R -->|yes, complex| G["Decision: which group?<br/>(repeat until it fits)"]
    G --> X["Decision: which action?"]
    R -->|no| X
    X -->|complete / human / wait| E["End, ask, or wait"]
    X -->|type text| T["Decision: which text?<br/>(phrases of the instruction)"] --> P
    X --> P["Policy check, then execute"]
    P -->|risky| H
    P --> L["Record step, loop"]
    L --> S
```

Each decision call gets the instruction, the history so far, the public window data, the options and the screenshot. Native handles never leave the process.

The decision model never writes free text. To open something it picks an allow-listed app or a URL found in the instruction. To type, it picks the field and then the text, from quoted strings and short word runs of the instruction (or asks a human).

### Plan path (`mode: "plan"`)

One LLM call turns the instruction and a text observation of the best-matching window into typed steps and success checks. Code runs the steps and evaluates the checks. A failure triggers a replan (up to 3, then a human). A plan with no check gets one review call, and a review that cannot prove the result ends as "Done, but nothing was verified".

## 6. Human in the loop

A run pauses with `awaiting_human` and a question: pick a window, approve a risky action, continue, or stop. Answers come from the console or `POST /agent/runs/{id}/respond`. An answer is recorded as a step and the run resumes where it stopped.

## 7. Models (12 Dec 2026, this machine)

| Role | Default | Why |
|---|---|---|
| Decision | `gemini:gemini-decision-1` | Native choice API, accepts screenshots, about 1-2 s per call, returns probabilities, up to 255 options |
| Plan | `gemini:gemini-3.5-flash-lite` | Accepts images, schema JSON; plan eval 6/6, median 6.4 s |
| LLM fallback | `gemini:gemini-3.5-flash-lite` | Answers when the Groq LLM is rate limited or down (`LLM_FALLBACK_MODELS`) |
| Missing-element finder | `FAST_VISION_MODEL` (default the planner's model) | Locates one element on a screenshot; recorded as level 1B |

Measured (6 default tasks):

| Path / model | Passed | Median | Calls per task |
|---|---|---|---|
| decision, `gemini-decision-1` | 6/6 (two runs) | 36 s* | 5.8 |
| decision, local `d3:2b` (before) | 1/6 | 139 s | 7.0 |
| plan, `gemini-3.5-flash-lite` | 6/6 | 6.4 s | 1.3 |

\* Includes free-tier rate-limit waits of up to 30 s. Calculator tasks take about 10 calls, because every button press is its own window choice plus action choice.

## 8. Security and safety

- API keys live only in `.env` (gitignored) and go only to their own provider.
- Window ids are opaque per-process HMACs; executing re-checks window identity and control availability.
- Risky controls are blocked until a human approves them.
- The console is excluded from capture, so the model never sees or targets it.

## 9. Known limits

- The decision path can only type text that appears in the instruction.
- A window is kept after a successful action, but re-chosen after a failure or when another window appears.
- A vision LLM's boxes are noisy for small elements (2 of 7 Paint controls located correctly); big areas such as a canvas work.
- The vision finder can name one canvas twice with different boxes; overlapping finds become a square drag across the area (a first version dragged between the two centres and drew nothing).
- Runs are held in memory and lost on restart.
- Free-tier quotas: Gemini decisions rate-limited several times in a 6-task eval.

## 10. Levels, one step, and failures (14 Dec 2026)

### 10.1 Levels and who decides what

```mermaid
flowchart LR
    classDef zero fill:#d9f2e6,stroke:#1b8a5a,color:#0b3d2a
    classDef oneA fill:#dce9ff,stroke:#2f6fdd,color:#0c2a5c
    classDef oneB fill:#fff1cc,stroke:#d19a00,color:#5c4300
    classDef two fill:#f3e0ff,stroke:#9b3fd1,color:#40125c
    classDef human fill:#ffe0e0,stroke:#d13f3f,color:#5c1212

    U([User task]):::human --> S0
    subgraph S0 [System 0: no model, free]
        direction TB
        A1[Look: windows, controls, screenshot]:::zero
        A2[Scan: YOLO + OCR numbered boxes]:::zero
        A3[Act: pattern or pointer, drag]:::zero
        A4[Check: did the region change]:::zero
        A5[Risk policy and window pin]:::zero
    end
    S0 -->|every choice| S1A
    subgraph S1A [System 1A: decision model]
        B1[Pick window]:::oneA
        B2[Pick action or system_* option]:::oneA
        B3[Pick a numbered box]:::oneA
    end
    S1A -->|need_vlm| S1B
    subgraph S1B [System 1B: vision LLM]
        C1[Find the one element with no box]:::oneB
    end
    S1A -->|system_llm, llm_outline, answer_llm| S2
    subgraph S2 [System 2: text LLM]
        D1[Outline, advice, written answer]:::two
    end
    S1A -->|risky, unsure, repeated| H([Human answers]):::human
    S1B --> S1A
    S2 -->|words only, ids removed| S1A
```

### 10.2 One step, in time order

```mermaid
flowchart TD
    classDef zero fill:#d9f2e6,stroke:#1b8a5a,color:#0b3d2a
    classDef oneA fill:#dce9ff,stroke:#2f6fdd,color:#0c2a5c
    classDef oneB fill:#fff1cc,stroke:#d19a00,color:#5c4300
    classDef two fill:#f3e0ff,stroke:#9b3fd1,color:#40125c
    classDef human fill:#ffe0e0,stroke:#d13f3f,color:#5c1212

    s1[1. Start gate: outline needed?]:::oneA --> s1b[LLM outline, ids stripped]:::two
    s1 --> s2
    s1b --> s2[2. Capture screen, list windows]:::zero
    s2 --> s3[3. Window: kept pin, or choose]:::oneA
    s3 --> s4[4. Choose action among controls and system options]:::oneA
    s4 -->|control| s5[Act on the control]:::zero
    s4 -->|system_point or system_drag| s6[5. Scan boxes]:::zero
    s6 --> s7[6. Pick a box]:::oneA
    s7 -->|need_vlm| s8[7. Vision LLM finds it]:::oneB
    s7 -->|box m N| s9
    s8 --> s9[8. Save annotated image, chosen box green]:::zero
    s9 --> s10[9. Risk policy on control and label]:::zero
    s10 -->|risky| h([Human approves]):::human
    s10 -->|ok| s11[10. Click or drag]:::zero
    h --> s11
    s5 --> s12
    s11 --> s12[11. Check the region changed, retry a drag once]:::zero
    s12 --> s2
    s4 -->|system_complete| s13[12. End gate: report back]:::oneA
    s13 -->|answer_llm| s14[LLM writes the answer]:::two
    s13 --> fin([Final message, status]):::human
    s14 -->|LLM down| err([Error, not Done]):::human
    s14 --> fin
```

### 10.3 Failure behaviour (new or confirmed this phase)

| Failure | What happens |
|---|---|
| Groq rate limit or outage | `FallbackLlm` tries `LLM_FALLBACK_MODELS` (Gemini flash lite); a daily quota fails at once (no 30 s sleep) |
| Decision model fails | Run ends `error` with the reason |
| Gate decision fails (start or end gate) | Gate skipped, run continues |
| Outline or advice LLM unavailable | Run continues without it |
| Written answer needed and no LLM answers | Run ends `error` with an explanation |
| `system_point` or `system_drag` finds nothing | Becomes a wait and counts as a failure; after two misses the option is no longer offered |
| Drag draws nothing | One retry, then the step is `uncertain` |
| Last action unconfirmed at completion | Status `completed`, message says to check the screen |
