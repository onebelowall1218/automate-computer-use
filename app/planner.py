from typing import Literal

from pydantic import BaseModel, Field, model_validator

ACTIONS = ["launch", "invoke", "set_toggle", "select", "expand", "collapse", "set_value", "submit", "read", "scroll"]


class Target(BaseModel):
    name: str | None = None
    control_type: str | None = None
    automation_id: str | None = None
    ordinal: int | None = None


class PlanStep(BaseModel):
    action: Literal[tuple(ACTIONS)]
    window: str | None = None
    target: Target | None = None
    text: str | None = None
    on: bool | None = None
    direction: Literal["up", "down"] | None = None
    app: str | None = None

    @model_validator(mode="after")
    def launch_names_an_app(self):
        if self.action == "launch" and not self.app:
            raise ValueError("launch needs app, the name of the app as typed into the Start menu search")
        return self

    @model_validator(mode="after")
    def toggles_use_set_toggle(self):
        kind = (self.target.control_type or "").lower() if self.target else ""
        if self.action in {"invoke", "select"} and kind in {"checkbox", "togglebutton", "switch"}:
            raise ValueError(f"use set_toggle (not {self.action}) for a {kind} control")
        return self


STATES = ("toggle=on", "toggle=off", "selected", "expanded", "collapsed")


class Check(BaseModel):
    kind: Literal["state_is", "value_contains", "title_contains", "window_exists"]
    window: str | None = None
    target: Target | None = None
    expected: str

    @model_validator(mode="after")
    def state_must_be_known(self):
        if self.kind == "state_is" and self.expected not in STATES:
            raise ValueError(f"state_is expected must be one of {STATES}")
        return self


class Plan(BaseModel):
    status: Literal["continue", "done", "stuck"]
    reason: str = ""
    steps: list[PlanStep] = Field(default_factory=list)
    checks: list[Check] = Field(default_factory=list)

    @model_validator(mode="after")
    def continue_needs_steps(self):
        if self.status == "continue" and not self.steps:
            raise ValueError('status "continue" needs at least one step')
        return self


SYSTEM_PROMPT = f"""You plan actions on a Windows desktop. Reply with JSON only.

Actions: launch (app), invoke, set_toggle (on true/false), select, expand, collapse,
set_value (text), submit (click the field, press Enter), read, scroll (direction up/down).
- invoke presses buttons and links. set_toggle is for CheckBox and switch controls, never invoke.
  select is only for choosing an item in a list or tab strip.
  To type text into a field use set_value. Always set window to the title of the window to act on.
- Give the complete list of steps that reaches the goal, not just the first one. One step per
  control, in the order a person would click them. Do not skip any. For
  arithmetic press the first number, then the operator, then the second number, then Equals (the
  last step), and add a value_contains check with the answer.
- A target names a control by name, control_type, automation_id or ordinal (1-based, by screen
  position). Use the exact names shown in the observation.
- window is a part of the title of the window the step acts on.
- launch opens an app from the Start menu by its name (for example Calculator, Notepad, Google Chrome).
  Never launch something that is already listed under Open windows.
- To open a web page, launch a browser, then set_value its address bar with the address, then submit it.
- status is "continue" when you give steps. Use "done" only if the goal is already achieved and
  no steps are needed. Use "stuck" with a reason if it cannot be done.
- checks prove the goal was reached. Only give a check whose result you can predict exactly from
  the observation (a display value, a toggle state). If the result is unknown, such as the page a
  link opens, give no checks.
  state_is (control state, expected like "toggle=on"), value_contains (control is named or holds
  the expected text, e.g. a display), title_contains (a window title), window_exists.

Example 1
Goal: Turn on the Dark mode switch in Settings
{{"status":"continue","steps":[{{"action":"set_toggle","window":"Settings","target":{{"name":"Dark mode"}},"on":true}}],"checks":[{{"kind":"state_is","window":"Settings","target":{{"name":"Dark mode"}},"expected":"toggle=on"}}]}}

Example 2
Goal: Click the third result link
Observation lines: Hyperlink "Result A" / Hyperlink "Result B" / Hyperlink "Result C"
{{"status":"continue","steps":[{{"action":"invoke","target":{{"name":"Result C","control_type":"Hyperlink"}}}}],"checks":[]}}

Example 3
Goal: Add 4 and 6 in the calculator
{{"status":"continue","steps":[{{"action":"invoke","window":"Calculator","target":{{"name":"Four"}}}},{{"action":"invoke","window":"Calculator","target":{{"name":"Plus"}}}},{{"action":"invoke","window":"Calculator","target":{{"name":"Six"}}}},{{"action":"invoke","window":"Calculator","target":{{"name":"Equals"}}}}],"checks":[{{"kind":"value_contains","window":"Calculator","target":{{"name":"Display"}},"expected":"10"}}]}}

Example 4
Goal: Multiply 3 by 5 in the calculator
Steps in order: Three, Multiply by, Five, Equals (the operator always sits between the two numbers).

Example 5
Goal: Open https://docs.python.org in Chrome
{{"status":"continue","steps":[{{"action":"launch","app":"Google Chrome"}}],"checks":[]}}
(the page itself is typed in the next plan, once the browser window shows its address bar)"""


def build_prompt(instruction, windows, observations, progress=()):
    """Return (system, user) text for one planning call; it never includes an image."""
    lines = [f"Goal: {instruction}", "", "Open windows:"]
    lines += [f"- {title}" for title in windows] or ["- (none)"]
    for title, rendered in observations.items():
        lines += ["", f'Observation of "{title}":', rendered]
    if progress:
        lines += ["", "Progress so far:"] + [f"- {item}" for item in progress]
    return SYSTEM_PROMPT, "\n".join(lines)
