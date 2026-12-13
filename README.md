# Desktop Controller

An AI agent that uses a Windows desktop the way a person does: it looks at the screen, picks one option from a short list, moves a cursor, clicks, checks that the screen changed, and asks a human before anything risky.

The point of the design is **cost and reliability**: a model never writes free-form code or coordinates. It only **chooses from a numbered list** that local code builds from the real UI, and cheap local work (UI Automation, YOLO + OCR) comes before any model call.

## How it works

```mermaid
flowchart LR
    classDef zero fill:#d9f2e6,stroke:#1b8a5a,color:#0b3d2a
    classDef oneA fill:#dce9ff,stroke:#2f6fdd,color:#0c2a5c
    classDef oneB fill:#fff1cc,stroke:#d19a00,color:#5c4300
    classDef two fill:#f3e0ff,stroke:#9b3fd1,color:#40125c
    classDef human fill:#ffe0e0,stroke:#d13f3f,color:#5c1212

    U([Task]):::human --> S0
    subgraph S0 [System 0: local code, no model, free]
        A1[Windows, controls, screenshot]:::zero
        A2[YOLO + OCR numbered boxes]:::zero
        A3[Click, type, drag, verify the change]:::zero
        A4[Risk policy, window pin]:::zero
    end
    S0 -->|every choice| S1A
    subgraph S1A [System 1A: decision model]
        B1[Pick window, action or box from a list]:::oneA
    end
    S1A -->|element has no box| S1B
    subgraph S1B [System 1B: vision LLM]
        C1[Find the one missing element]:::oneB
    end
    S1A -->|needs words| S2
    subgraph S2 [System 2: text LLM]
        D1[Outline, advice, written answer]:::two
    end
    S1A -->|risky, unsure, repeated| H([Human answers in the console]):::human
    S1B --> S1A
    S2 -->|words only, ids removed| S1A
```

| Level | Does | Cost |
|---|---|---|
| System 0 | Reads the desktop with Windows UI Automation, scans canvases and games with a local YOLO + OCR model, performs and verifies every action | none |
| System 1A | A *decision model* picks one option (up to 255 per call) | one call per step |
| System 1B | A vision LLM finds the one element that has no box | only when needed |
| System 2 | A text LLM writes an outline, advice or a final answer | only when needed |

Engineering points:

- **Choose, never invent.** The model returns an option id; Python validates it and re-discovers the control before acting, so a bad answer cannot click an arbitrary place.
- **Fallback chains.** Every model has an ordered fallback list; a daily quota fails at once instead of sleeping. A needed answer that cannot be written ends the run as `error`, never "Done.".
- **Safety.** A risk policy stops on controls such as delete, send, buy or close and waits for a human; repeated failures and low confidence also hand over to the human.
- **Verification.** After a click or drag the dragged region is compared before and after; a drag that draws nothing is retried once, then marked `uncertain`.
- **Traceable.** Every run writes `logs/runs/<id>/run.md` (readable, with screenshots) and `trace.json` (data). For perception steps the saved image shows **every detected box (pink-red controls, blue text) and the chosen one in green**.
- **Tested.** 170 unit tests plus a real-desktop eval suite (`evals/`) that runs without any model.

Design documents: [HLD](app/docs/hld.md), [LLD](app/docs/lld.md), [usage guide](app/docs/usage_guide.md), [evals](app/docs/evals.md), [metrics](metrics.md).

## Quick start (Windows 10 or 11)

You need **Python 3.10 or newer** from [python.org](https://www.python.org/downloads/) (the installer includes tkinter, which the cursor overlay and console use) and **one free Gemini API key** from [Google AI Studio](https://aistudio.google.com/apikey).

```powershell
git clone <repository-url>
cd <repository-folder>
powershell -ExecutionPolicy Bypass -File setup.ps1
```

`setup.ps1` creates the virtual environment `env\`, installs `requirements.txt` (PyTorch and YOLO make this a few GB, so allow several minutes) and copies `.env.example` to `.env`. Then open `.env` and paste your key:

```text
gemini_api_key=YOUR_KEY_HERE
```

Start the server and the side console:

```powershell
.\run.ps1
```

Type a task in the small console window (bottom-right corner), for example `Compute 2 plus 3 in the calculator`, and press Enter. Keep your hands off the mouse while the agent works. The first screen scan loads the YOLO model (about 11 s, and the checkpoint downloads once); later scans take about 3 s.

Prefer plain HTTP? With the server running (`http://127.0.0.1:8000/docs` has the interactive API):

```powershell
curl.exe -X POST http://127.0.0.1:8000/agent/run -H "Content-Type: application/json" -d "{\"instruction\": \"Open Paint and draw one circle on the canvas\"}"
```

Manual start without the scripts:

```powershell
env\Scripts\python.exe -m uvicorn app.main:app
env\Scripts\python.exe -m app.console
```

### Look at what the agent did

```powershell
env\Scripts\python.exe -m app.runs list
env\Scripts\python.exe -m app.runs show <run id or first characters>
env\Scripts\python.exe -m app.runs clean --keep 50
```

Open `logs\runs\<id>\run.md` for the step-by-step journal with screenshots.

### Run the tests

```powershell
env\Scripts\python.exe -m unittest discover -s tests -t .
```

### Troubleshooting

| Problem | Fix |
|---|---|
| `setup.ps1` cannot be run | Use the command above with `-ExecutionPolicy Bypass`, or run PowerShell as your user |
| `Python was not found` | Install Python from python.org and tick "Add python.exe to PATH" |
| Port 8000 is busy | `.\run.ps1 -Port 8765` |
| 429 / rate limit | Free tiers are limited; add a second provider in `.env` (see `.env.example`) or wait |
| The agent does nothing in an admin (elevated) window | Windows blocks input into elevated windows from a normal process; start the server from an elevated PowerShell |
| First step is slow | The YOLO model is loading and its checkpoint downloads once (needs internet) |

## Settings

All settings live in `.env` (see `.env.example`): models (`DECISION_MODEL`, `PLANNER_MODEL`, fallbacks), `ACTUATOR`, `CURSOR_OVERLAY`. Provider details and measured model comparisons are in the [usage guide](app/docs/usage_guide.md).

## API

| Endpoint | Purpose |
|---|---|
| `GET /health` | Is the server running |
| `GET /screen` | PNG of the whole virtual desktop |
| `GET /windows`, `GET /windows/{id}/controls`, `GET /windows/{id}/decision-space` | What the agent sees, with opaque window ids (no native handles) |
| `POST /decide` | One decision for an instruction, nothing executed |
| `POST /agent/run` | Run the agent loop (`mode`: `decision` or `plan`, `max_steps`, `background`) |
| `POST /agent/runs/{id}/respond` | Answer a question from the agent (approve a risky click, pick a window) |
| `GET /agent/runs`, `GET /agent/runs/{id}`, `GET /agent/runs/{id}/events` | Runs, and a server-sent event stream of one |
| `GET /metrics` | Calls, tokens and fallbacks since the server started |

## Project structure

```text
app/
  main.py              HTTP API
  agent.py             sessions: start, pause for a human, resume
  decision_loop.py     decision mode: one action at a time, retries, completion
  decision_engine.py   window -> action -> box selection
  gates.py             start gate (outline) and end gate (answer)
  windows.py, observation.py, selectors.py    UI Automation discovery
  actuators.py, pointer.py, overlay.py, motion.py   real clicks, cursor glide, green highlight
  perception/          YOLO + OCR scan, fusion, numbered boxes, vision finder, annotated images
  models/              decision and LLM providers, fallback chains
  policy.py            risky controls need a human
  run_journal.py       run.md and trace.json
  runs.py              python -m app.runs
  console/             side window for tasks and questions
evals/                 real-desktop task suite (no model calls)
tests/                 unit tests
```

## Current limits

- Windows only (it uses Windows UI Automation and the Win32 API); `requirements.txt` installs on macOS and Linux for development, but the agent does not run there. Needs a visible desktop session (no lock screen).
- The vision finder is noisy for very small elements; the screen-change check catches a drag that draws nothing, not one that lands in the wrong place.
- A window with about 180 options costs about 18k input tokens per decision.
- Free API tiers are rate limited.
- Phase 5, a published benchmark against baselines, is not done yet.

## License

The code in this repository is released under the [MIT License](LICENSE).

**Third-party notice:** the perception module uses [Ultralytics](https://github.com/ultralytics/ultralytics) and a YOLO checkpoint, both licensed **AGPL-3.0**. If you redistribute or host a service that includes them, AGPL-3.0 terms apply to that combination. The checkpoint is downloaded on first use and is not stored in this repository.
