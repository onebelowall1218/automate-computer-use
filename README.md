# Windows Desktop Controller

A Python-based Windows desktop automation controller powered by Ollama's `d3:4b` decision model.

The system observes the desktop, discovers available UI controls, generates possible actions, and uses d3 to select the next action.

The long-term objective is to build an iterative desktop agent capable of executing multi-step tasks with verification, execution history, and human handover.

## Architecture

```mermaid
flowchart TD
    A["User Instruction"] --> B["Screen Capture"]
    B --> C["UI Control Discovery"]
    C --> D["Dynamic Decision Space"]
    D --> E["d3 Decision Engine"]
    E --> F["Action Executor"]
    F --> G["Verification"]
    G --> H["Execution History"]
    H --> B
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
| Decision Model | Ollama d3:4b |
| API Testing | Postman |

## Project Structure

```text
desktop-controller/
├── app/
│   ├── main.py
│   ├── control_discovery.py
│   ├── decision_space.py
│   ├── decision_engine.py
│   ├── action_executor.py
│   └── agent.py
├── requirements.txt
└── README.md
```

## Prerequisites

- Windows 10 or Windows 11
- Python 3.10+
- Ollama installed and running
- `d3:4b` model available locally
- Postman (optional, for API testing)

Pull the model if it is not already available:

```bash
ollama pull d3:4b
```

Ollama API endpoint:

```text
http://localhost:11434/v1/systemone
```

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
pip install fastapi uvicorn mss pywinauto requests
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

Captures the primary monitor and returns a PNG image.

### 3. Discover Windows

```http
GET /windows
```

Returns visible desktop windows and their metadata.

### 4. Discover Window Controls

```http
GET /windows/{hwnd}/controls
```

Discovers UI Automation controls in the specified window.

Example:

```http
GET /windows/1639136/controls
```

### 5. Generate Decision Space

```http
GET /windows/{hwnd}/decision-space
```

Generates possible actions from the discovered controls and their supported UI Automation patterns.

### 6. Get d3 Decision

```http
POST /decide
Content-Type: application/json
```

Example request:

```json
{
  "hwnd": 1639136,
  "instruction": "Make the text in Notepad bold."
}
```

The decision engine:
- Captures the screen.
- Discovers controls.
- Builds available choices.
- Sends the instruction, screenshot, and choices to d3.
- Returns the selected choice and model output.

### 7. Execute an Action

```http
POST /execute
Content-Type: application/json
```

Example request:

```json
{
  "hwnd": 1639136,
  "choice_id": "control_69_toggle"
}
```

The initial executor only permits the Bold toggle in Notepad.

### 8. Run the Agent

```http
POST /agent/run
Content-Type: application/json
```

Example request:

```json
{
  "hwnd": 1639136,
  "instruction": "Make the text in Notepad bold."
}
```

The orchestrator runs a bounded decision-execution loop with a maximum of 10 steps.

## Current Capabilities

- Primary monitor screen capture.
- Windows application discovery.
- UI Automation control discovery.
- Supported-pattern detection.
- Dynamic action-choice generation.
- Screenshot-based d3 decision-making.
- Decision probability output.
- Initial allowlisted UI action execution.
- Bounded agent orchestration.
- Basic decision and execution history.

## Current Limitations

- Only a small subset of UI actions can be executed.
- Action verification is not implemented.
- Task completion is not independently verified.
- Human handover currently returns a handover status but does not support resuming.
- The agent uses a fixed maximum of 10 steps.
- History is currently in memory and is not persisted.
- The screenshot currently captures the primary monitor rather than cropping to the target window.
- Model probabilities are not calibrated confidence guarantees.

## Development Roadmap

| Milestone | Description | Status |
|---|---|---|
| M1 | Screen capture | Complete |
| M2 | Window and control discovery | Complete |
| M2.1 | UI Automation patterns | Complete |
| M3 | Dynamic decision-space generation | Complete |
| M4 | d3 decision engine | Implemented and tested |
| M5 | Initial action executor | Implemented |
| M6 | Agent orchestrator | Initial implementation |
| M7 | Action verification | Pending |
| M8 | Human handover and resume | Pending |
| M9 | Reliable end-to-end execution | Pending |

## Design Principles

- d3 makes decisions; Python executes them.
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