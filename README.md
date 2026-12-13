# Windows Desktop Controller

A Python-based Windows desktop automation controller driven by decision models (default: Gemini `gemini-decision-1`), with an LLM plan mode.

The system observes the desktop, discovers available UI controls, generates possible actions, and asks a decision model to select the next action. Design: [HLD](app/docs/hld.md), [LLD](app/docs/lld.md).

The long-term objective is to build an iterative desktop agent capable of executing multi-step tasks with verification, execution history, and human handover.

## Architecture

```mermaid
flowchart TD
    A["User Instruction"] --> B["Virtual Desktop Screenshot"]
    B --> C["Visible Window Discovery"]
    C --> D["Controls per Window"]
    D --> E["Window-scoped Dynamic Choices"]
    E --> F["Decision Model Selects Window and Action"]
    F --> G{"Unique target?"}
    G -->|No| H["Ask for clarification"]
    G -->|Yes| I["Resolve opaque window ID internally"]
    I --> J["Rediscover and validate controls"]
    J --> K["Allowlisted UI Automation Action"]
    K --> L["Execution History"]
    L --> B
```

## Tech Stack

| Component | Technology |
|---|---|
| Language | Python |
| API Framework | FastAPI |
| Server | Uvicorn |
| Screen Capture | MSS |
| UI Automation | PyWinAuto |
| HTTP Client | Requests |
| Decision Model | Gemini `gemini-decision-1` (or local Ollama `d3:2b`) |
| LLM | Groq `qwen/qwen3.8-27b`, falling back to Gemini `gemini-3.5-flash-lite` |
| Screen perception | YOLO + RapidOCR (local), numbered boxes for canvases and games; each perception step saves an annotated image in the run log (all boxes, the chosen one in green) |
| API Testing | Postman |

## Project Structure

```text
desktop-controller/
├── app/
│   ├── main.py             HTTP routes and request logging
│   ├── windows.py          window and control discovery, opaque window ids
│   ├── plan_loop.py        plan mode: one text-only plan, run, verify
│   ├── decision_loop.py    decision mode: one action at a time
│   ├── planner.py          plan schema, prompt, validators
│   ├── models/             decision/ and llm/ providers, factories, http, errors
│   ├── config.py           .env loader
│   ├── apps.py             launch allow-list
│   ├── checks.py           success checks
│   ├── observation.py      compact, diffable window snapshots
│   ├── selectors.py        find a control by name, type, id or position
│   ├── primitives.py       verified UI Automation actions
│   ├── policy.py           risky controls need human approval
│   ├── decision_space.py   controls -> action choices
│   ├── screen.py           screen capture and model-sized image encoding
│   ├── decision_engine.py  window selection -> action routing -> action selection
│   ├── action_executor.py  revalidation, allowlist, execution
│   ├── agent.py            decide/act loop, pausable sessions
│   ├── console/            side window for answering the agent
│   ├── run_journal.py      numbered steps, timing, Markdown journal
│   └── logging_config.py
├── evals/                  real-desktop task suite, no model calls
├── tests/
├── requirements.txt
└── README.md
```

See [app/docs/usage_guide.md](app/docs/usage_guide.md) for running the agent and answering its questions, and [app/docs/evals.md](app/docs/evals.md) for the primitives, observation and evals.

## Steps

A step is one unit of work: a single model call (`window_selection`, `action_routing`,
`action_selection`), an action `execute`, or a `wait`. Steps are numbered per run, timed,
logged, and written to `logs/runs/<run_id>/run.md` with the screenshot they were decided on.

## Prerequisites

- Windows 10 or Windows 11
- Python 3.10+
- API keys in `.env`: `gemini_api_key` (and `groq_api_key` if you use Groq)
- Optional: Ollama with `d3:2b` for a local decision model (`DECISION_MODEL=ollama:d3:2b`)
- Postman (optional, for API testing)

See [app/docs/usage_guide.md](app/docs/usage_guide.md) for model settings.

## Installation

Clone the repository:

```bash
git clone <repository-url>
cd desktop-controller
```

Create a virtual environment:

```bash
python -m venv .venv
```

Activate it:

```bash
.venv\Scripts\activate
```

Install dependencies:

```bash
pip install fastapi uvicorn mss pywinauto requests Pillow
```

## Running the Application

Start the FastAPI server:

```bash
uvicorn app.main:app --reload
```

API documentation:

```text
http://127.0.0.1:8000/docs
```

## API Endpoints

### 1. Health Check

```http
GET /health
```

Checks whether the FastAPI application is running.

### 2. Capture Screen

```http
GET /screen
```

Captures the full virtual desktop and returns a PNG image.

### 3. Discover Foreground Window Controls

```http
GET /controls
```

Returns controls for the foreground window as a developer diagnostic. It
returns an opaque `window_id` and no native handles. The agent does not use the
foreground window as its implicit task target.

### 4. Discover Windows

```http
GET /windows
```

Returns visible desktop windows and their metadata. Each window has an opaque
`window_id`; Windows handles are not returned. IDs remain valid while the
server process is running. Refresh this endpoint after a server restart.

Example response:

```json
{
  "windows": [
    {
      "window_id": "win_8d41c2f08a91d4e7",
      "title": "Untitled - Notepad",
      "class_name": "Notepad",
      "process_id": 7340,
      "rectangle": {"left": 120, "top": 80, "right": 920, "bottom": 680}
    }
  ]
}
```

### 5. Discover Window Controls

```http
GET /windows/{window_id}/controls
```

Discovers UI Automation controls in the specified window. The response
contains the opaque `window_id` and control metadata without native handles.

### 6. Generate Decision Space

```http
GET /windows/{window_id}/decision-space
```

Generates possible actions from the selected window's controls and their
supported UI Automation patterns. Choice IDs are scoped to the window.

### 7. Get a Decision

```http
POST /decide
Content-Type: application/json
```

Example request:

```json
{
  "instruction": "Make the text in Notepad bold."
}
```

The decision engine captures the virtual desktop, discovers visible windows
and their actionable controls, then sends the instruction, screenshot, window
metadata, controls, and choices to the decision model, which selects one window-scoped choice.
If no visible windows are found or the decision model requests clarification, the response
includes `status: "awaiting_human"`, a clarification message, and candidate
windows when available. Name a candidate or include its `window_id` in a new
instruction request; the agent does not keep resumable clarification sessions.

### 8. Execute an Action

```http
POST /execute
Content-Type: application/json
```

Example request:

```json
{
  "window_id": "win_8d41...",
  "choice_id": "win_8d41_control_69_toggle"
}
```

The low-level executor only permits the Bold toggle in Notepad. The endpoint
accepts an opaque `window_id`, never a Windows handle.

### 9. Run the Agent

```http
POST /agent/run
Content-Type: application/json
```

Example request:

```json
{
  "instruction": "Make the text in Notepad bold."
}
```

The orchestrator runs a bounded decision-execution loop with a maximum of 10
steps. It selects among all visible windows, and asks the caller to clarify by
resubmitting the instruction if the target window is ambiguous.

## Current Capabilities

- Full virtual desktop screen capture.
- Windows application discovery.
- Opaque window IDs at HTTP boundaries; handles remain internal.
- UI Automation control discovery.
- Supported-pattern detection.
- Dynamic action-choice generation.
- Screenshot-based decision-model choices.
- Decision probability output.
- Initial allowlisted UI action execution.
- Bounded agent orchestration.
- Basic decision and execution history.

## Current Limitations

- Only a small subset of UI actions can be executed.
- Action verification is not implemented.
- Task completion is not independently verified.
- Human handover currently returns a handover status but does not support resuming.
- The agent stops after 30 steps (model calls, executions and waits each count).
- History is currently in memory and is not persisted.
- Screenshots cover the full virtual desktop and are not cropped to a selected window.
- Model probabilities are not calibrated confidence guarantees.

## Development Roadmap

| Milestone | Description | Status |
|---|---|---|
| M1 | Screen capture | Complete |
| M2 | Window and control discovery | Complete |
| M2.1 | UI Automation patterns | Complete |
| M3 | Dynamic decision-space generation | Complete |
| M4 | Decision engine | Implemented and tested |
| M5 | Initial action executor | Implemented |
| M6 | Agent orchestrator | Initial implementation |
| M7 | Action verification | Pending |
| M8 | Human handover and resume | Pending |
| M9 | Reliable end-to-end execution | Pending |

## Design Principles

- The decision model makes decisions; Python executes them.
- Choices are generated dynamically from the current UI.
- Decisions must be validated before execution.
- Controls must be rediscovered before actions are performed.
- Execution must remain bounded and allowlisted.
- Actions must eventually be verified against the resulting UI state.
- Sensitive operations require human approval.

## Development Philosophy

Build a working prototype first and improve it iteratively.

Prioritize:
1. Correctness.
2. Observable execution.
3. Reliable verification.
4. Safety.
5. Multi-step task support.

Avoid introducing unnecessary frameworks or additional LLMs.

## License

Add your preferred license before public distribution.
