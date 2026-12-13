from collections import Counter
from dataclasses import dataclass, field
from types import SimpleNamespace
from functools import partial
import json
import logging

from pydantic import BaseModel
import requests

from app.decision_space import (COMMON_APP_NAMES, OPEN_APP, build_action_choices, launch_choices, llm_help_choices,
                                switch_choices, system_choices, text_choices)
from app import pointer
from app.models.errors import ModelError
from app.perception.elements import Element
from app.pointing import DRAG, POINT, point_choices, window_area
from app.screen import capture_origin, capture_png, encode_for_model
from app.observation import observe, snapshot_controls
from app.windows import SHELL_CLASSES, get_open_windows, public_window

logger = logging.getLogger(__name__)

SYSTEM_CHOICE_COUNT = len(system_choices())
SYSTEM_IDS = {choice["id"] for choice in system_choices()}
GROUP_PREVIEW_LABELS = 10
GROUP_LABEL_CHARS = 60
ACTION_COUNTS_SHOWN = 4
READ_CHOICE_CAP = 60  # above this many actions a window's read choices are left out (the screenshot and LLM help read)
APP_SYSTEM = ("Reply with JSON {\"text\": ...}: the plain name of the Windows app the task needs, as a person would type it "
              "into the Start menu search (for example Calculator, Notepad, Paint, Google Chrome). Empty string if unsure.")
TEXT_SYSTEM = ("Reply with JSON {\"text\": ...}: exactly the text the instruction wants typed into the described field, "
               "nothing more. Use an empty string when the instruction gives no such text.")
CONTROL_FIELDS = ("id", "name", "control_type", "class_name", "automation_id", "visible", "enabled", "rectangle", "supported_patterns")

NO_WINDOWS_MESSAGE = "No visible application windows were found. Open the target application and resubmit the instruction."
INSPECT_FAILED_MESSAGE = "I could not inspect the visible application windows. Check UI Automation access and resubmit the instruction."
CLARIFICATION_MESSAGE = ("I need clarification before continuing. Please identify the target window by title or window_id, "
                         "or clarify the instruction, then resubmit it.")
DRAG_SIDE = 0.4  # a drag across an area is a square this share of its shorter side, round its centre
INVALID_CHOICE_MESSAGE = "The decision model returned a choice that is not available. No action was executed."


class TypedText(BaseModel):
    text: str = ""


@dataclass
class Extras:
    """What the session adds to a decision: an LLM outline or advice, a note, choices to leave out, and whether an LLM may be asked."""

    outline: list = field(default_factory=list)
    advice: str = ""
    note: str = ""
    avoid: frozenset = frozenset()
    allow_llm_help: bool = False
    allow_point: bool = False
    perception: object = None  # finds numbered boxes on the screen for system_point
    pin_windows: frozenset | None = None  # windows open when the pinned one was kept; the pin holds only while they stay the same

    def state(self):
        shown = {"outline": self.outline, "llm_advice": self.advice, "note": self.note}
        return {key: value for key, value in shown.items() if value}


@dataclass
class Decision:
    status: str = "decided"  # decided | awaiting_human | invalid_decision
    choice_id: str | None = None
    confidence: float | None = None
    message: str | None = None
    window: dict | None = None  # internal window record, includes the native handle
    windows: list = field(default_factory=list)  # public view of every visible window
    choices: list = field(default_factory=list)
    text: str | None = None  # what to type, for a choice that requires input
    point: tuple | None = None  # screen point to click, for a system_point choice (where a system_drag starts)
    point_end: tuple | None = None  # where a system_drag ends
    point_missed: str = ""  # the system_point or system_drag choice that found nothing, so it became a wait
    target: object = None  # what is at that point (its label), checked by the risk policy

    @property
    def choice(self):
        return next((c for c in self.choices if c["id"] == self.choice_id), None)

    def to_response(self, instruction):
        response = {
            "instruction": instruction,
            "status": self.status,
            "windows": self.windows,
            "total_choices": len(self.choices),
            "choices": self.choices,
            "decision": {"answers": {"next_action": {
                "choice": self.choice_id,
                "confidence": self.confidence,
            }}},
        }
        if self.text is not None:
            response["text"] = self.text
        if self.message:
            response["message"] = self.message
        if self.status == "awaiting_human":
            response["candidates"] = self.windows
        return response


def decide(instruction, history, run, model, pinned_window_id=None, text_llm=None, extras=None) -> Decision:
    """Pick a window (or use the human's pick), then an action in it; one step per model call."""
    png = capture_png()
    run.save_screenshot(png)
    image = encode_for_model(png)
    extras = extras or Extras()
    ask = partial(ask_choice, run, model, image, extra_state=extras.state())

    try:
        windows = get_open_windows()
    except Exception as error:
        logger.warning("window_discovery_failed run_id=%s error=%s", run.run_id, error)
        return Decision(status="awaiting_human", message=INSPECT_FAILED_MESSAGE)
    if not windows:
        return Decision(status="awaiting_human", message=NO_WINDOWS_MESSAGE)
    public_windows = [public_window(window) for window in windows]

    if extras.pin_windows is not None and extras.pin_windows != {w["window_id"] for w in public_windows}:
        pinned_window_id = None  # a window appeared or closed (a dialog?): choose again
    window = next((w for w in windows if w["window_id"] == pinned_window_id), None)
    kept = window is not None and extras.pin_windows is not None
    if window:
        choice_id, confidence = f"window_{pinned_window_id}", None
    else:
        launches = launch_choices()
        window, choice_id, confidence = _select_window(ask, instruction, windows, history, launches)
        if choice_id == OPEN_APP:
            return _open_app_decision(ask, run, text_llm, instruction, history, model.max_choices - 1, public_windows, launches, confidence)
    if choice_id == "system_human":
        return Decision("awaiting_human", choice_id, confidence, CLARIFICATION_MESSAGE, windows=public_windows)
    if window is None:
        raise ValueError("The window selection model returned an unknown window.")

    try:
        controls = snapshot_controls(observe(window["handle"], clickable=True))
    except Exception as error:
        raise ValueError(f"The selected window can no longer be inspected: {error}")

    actions = [a for a in build_action_choices(controls, window["window_id"], window["title"]) if a["id"] not in extras.avoid]
    if len(actions) > READ_CHOICE_CAP:
        actions = [a for a in actions if a["action"] != "read"]
    window_view = public_window(window)
    early_choice = None
    helper = (llm_help_choices() if extras.allow_llm_help else []) + (point_choices() if extras.allow_point else []) + (switch_choices() if kept else [])
    helper = [choice for choice in helper if choice["id"] not in extras.avoid]
    limit = model.max_choices - SYSTEM_CHOICE_COUNT - len(helper)
    if len(actions) > limit:  # only complex windows are routed through action groups first
        actions, early_choice = _narrow_actions(ask, instruction, window_view, actions, history, limit)

    if early_choice:
        choice_id, confidence = early_choice
        choices = system_choices() if choice_id in SYSTEM_IDS else []
    else:
        choices = actions + system_choices() + helper
        choice_id, confidence = _select_action(ask, instruction, window_view, controls, actions, history, helper)

    decision = Decision(choice_id=choice_id, confidence=confidence, window=window, windows=public_windows, choices=choices)
    if decision.choice is None:
        decision.status, decision.message = "invalid_decision", INVALID_CHOICE_MESSAGE
    elif choice_id == "system_human":
        decision.status, decision.message = "awaiting_human", CLARIFICATION_MESSAGE
    elif choice_id in (POINT, DRAG):
        steps = [instruction] if choice_id == POINT else [f"{instruction} (the spot where the drag STARTS, on the surface being dragged across, not a tool or button)", f"{instruction} (the spot where the drag ENDS, on the same surface)"]
        found = [_find_element(run, model, extras, window, controls, step, history) for step in steps]
        if None in found:  # not on screen, or perception failed: look again
            decision.choice_id, decision.point_missed = "system_wait", choice_id
        else:
            decision.point, decision.point_end = (found[0].center, None) if choice_id == POINT else _drag_ends(*found)
            decision.target = SimpleNamespace(name=" ".join(e.label for e in found), automation_id="")
    elif decision.choice["requires_input"]:
        decision.text = _select_text(ask, instruction, decision.choice, history, model.max_choices - 1)
        if decision.text is None and text_llm:
            decision.text = _llm_text(run, text_llm, instruction, decision.choice)
        if decision.text is None:
            decision.status, decision.message = "awaiting_human", CLARIFICATION_MESSAGE
    return decision


def ask_choice(run, model, image, kind, state, instructions, criteria, extra_state=None):
    """Ask the decision model one single-choice question as a recorded step; return (choice, confidence). `image` may be a list."""
    state = {**state, **(extra_state or {})}
    with run.step(kind) as step:
        step.choices = len(criteria)
        run.emit("choices", kind=kind, total=len(criteria), by_action=_action_counts(kind, criteria))
        answer = model.choose(state, [image] if isinstance(image, str) else image, instructions, criteria)
        step.choice_id, step.confidence, step.label = answer.choice, answer.confidence, criteria[answer.choice]
        step.model, step.input_tokens, step.fallback = answer.model or None, answer.prompt_tokens, answer.fallback
        if answer.probabilities:
            top = sorted(answer.probabilities.items(), key=lambda item: -item[1])[:3]
            step.detail = json.dumps({key: round(value, 3) for key, value in top}, indent=2)
    return answer.choice, answer.confidence


def _find_element(run, model, extras, window, controls, instruction, history):
    """Scan the window's pixels (a System 0 step, no model), then let the decision model pick a box. None when nothing was found."""
    pointer.bring_to_front(window["handle"])  # the scan sees a fresh screenshot with this window on top
    perception = extras.perception
    try:
        with run.step("scan") as step:
            scene = perception.scan(capture_png(), capture_origin(), _uia_elements(controls), window_area(window))
            step.label, step.detail = f"{len(scene.elements)} boxes", json.dumps(scene.timings)
    except Exception as error:  # the step records the failure; the run looks again instead of crashing
        logger.warning("scan_failed run_id=%s error=%s", run.run_id, " ".join(str(error).split())[:200])
        return None
    ask = partial(ask_choice, run, model, extra_state=extras.state())
    return perception.resolve(scene, instruction, history, ask, model.max_choices, run)


def _drag_ends(start, end):
    """Where a drag starts and ends. Two finds on the same area (a canvas named twice) drag a square across its middle, so a drawn oval is a circle."""
    if not (_inside(start.center, end.bbox) or _inside(end.center, start.bbox)):
        return start.center, end.center
    left, top, right, bottom = max((start.bbox, end.bbox), key=lambda box: (box[2] - box[0]) * (box[3] - box[1]))
    (x, y), half = ((left + right) / 2, (top + bottom) / 2), min(right - left, bottom - top) * DRAG_SIDE / 2
    return (round(x - half), round(y - half)), (round(x + half), round(y + half))


def _inside(point, bbox):
    return bbox[0] <= point[0] <= bbox[2] and bbox[1] <= point[1] <= bbox[3]


def _uia_elements(controls):
    return [Element(c["control_type"], c["name"], tuple(c["rectangle"].values()), 1.0, "uia") for c in controls if c.get("name") and c.get("rectangle")]


def _action_counts(kind, criteria):
    """A short breakdown of the options, e.g. {'Invoke control': 14, 'Type text into': 2}; only for action choices."""
    if kind != "action_selection":
        return {}
    counts = Counter(label.split(":")[0] for label in criteria.values())
    return dict(counts.most_common(ACTION_COUNTS_SHOWN))


def _open_app_decision(ask, run, text_llm, instruction, history, limit, public_windows, launches, confidence):
    """The model chose to open an app: pick its name from hints and the instruction (an LLM only if none fits)."""
    field = {"label": "Name of the app to open"}
    name = _select_text(ask, instruction, field, history, limit, app=True)
    if name is None and text_llm:
        name = _llm_text(run, text_llm, instruction, field, APP_SYSTEM)
    if name is None:
        return Decision("awaiting_human", OPEN_APP, confidence, "Which app should I open?", windows=public_windows)
    return Decision(choice_id=OPEN_APP, confidence=confidence, text=name, windows=public_windows, choices=launches)


def _select_window(ask, instruction, windows, history, launches):
    windows = [w for w in windows if w["class_name"] not in SHELL_CLASSES]
    criteria = {f"window_{w['window_id']}": f"{w['title'] or 'Untitled window'} ({w['class_name'] or 'unknown class'}, {w['window_id']})"
                for w in windows}
    criteria |= {c["id"]: c["label"] for c in launches}
    criteria["system_human"] = "Ask the user which window to use"
    state = {
        "instruction": instruction,
        "visible_windows": [public_window(w) for w in windows],
        "previous_actions_and_observations": history,
        "selection_guidance": ("Choose the single window that best matches the instruction, using the screenshot and window titles. "
                               "If the app the instruction needs is not open, choose open_app; never choose system_human just because an app is missing. "
                               "Choose system_human only if several open windows match equally. Never invent a window identifier."),
    }
    instructions = "Choose one window, open_app if the needed app is not open, or system_human if the target is ambiguous."
    choice, confidence = ask("window_selection", state, instructions, criteria)
    window = next((w for w in windows if f"window_{w['window_id']}" == choice), None)
    return window, choice, confidence


def _select_text(ask, instruction, choice, history, limit, app=False):
    """Pick the text to type (or the app to open) from phrases of the instruction; None when the model asks a human."""
    texts = text_choices(instruction, limit, COMMON_APP_NAMES if app else ())
    verb, kind = ("Open", "app_name_selection") if app else ("Type", "text_selection")
    guidance = ("Choose the app the instruction needs, even if it is not named outright. Choose system_human if none fits."
                if app else "Choose exactly the text the instruction asks to type, nothing more. Choose system_human if it is not there.")
    criteria = {key: f'{verb} "{text}"' for key, text in texts.items()} | {"system_human": "Ask the user"}
    state = {"instruction": instruction, "action": choice["label"], "previous_actions_and_observations": history, "selection_guidance": guidance}
    choice_id, _ = ask(kind, state, f"Choose: {choice['label']}.", criteria)
    return texts.get(choice_id)


def _llm_text(run, text_llm, instruction, choice, system=TEXT_SYSTEM):
    """The rare case: no phrase of the instruction fits, so one small LLM call writes the text. None when it cannot."""
    try:
        with run.step("text") as step:
            result = text_llm().ask_json(TypedText, system, f"Instruction: {instruction}\nField: {choice['label']}")
            step.model, step.input_tokens, step.output_tokens = result.model or None, result.prompt_tokens, result.output_tokens
            step.label = f'type "{result.value.text[:40]}"' if result.value.text else "no text found"
    except (ModelError, requests.RequestException, RuntimeError) as error:
        logger.warning("llm_text_failed run_id=%s error=%s", run.run_id, " ".join(str(error).split())[:200])
        return None
    return result.value.text.strip() or None


def _narrow_actions(ask, instruction, window_view, actions, history, limit):
    """Route through groups of actions until one group fits the model's choice limit.

    Returns (actions, None), or (None, (choice_id, confidence)) when the model
    picked a system choice or an invalid group.
    """
    node = _group_choices(actions, limit)
    while "groups" in node:
        criteria = {f"action_group_{index}": _describe_group(group) for index, group in enumerate(node["groups"])}
        criteria.update({c["id"]: c["label"] for c in system_choices()})
        state = {
            "instruction": instruction,
            "selected_window": window_view,
            "previous_actions_and_observations": history,
            "selection_guidance": "Choose the group containing actions most relevant to the instruction. Choose a system option only when appropriate.",
        }
        instructions = "Choose the action group most likely to contain the needed action, or choose a system option."
        choice, confidence = ask("action_routing", state, instructions, criteria)
        index = _group_index(choice, len(node["groups"]))
        if index is None:
            return None, (choice, confidence)
        node = node["groups"][index]
    return node["actions"], None


def _select_action(ask, instruction, window_view, controls, actions, history, helper=()):
    action_ids = {action["control_id"] for action in actions}
    relevant = [{key: c[key] for key in CONTROL_FIELDS if key in c} for c in controls if c["id"] in action_ids]
    state = {
        "instruction": instruction,
        "selected_window_and_controls": [{**window_view, "controls": relevant, "controls_available": True}],
        "previous_actions_and_observations": history,
        "selection_guidance": (
            "Use the desktop screenshot and the selected window's available controls. "
            "Choose only an available action for this window. Use system_wait if the "
            "desktop is changing, system_human if the task cannot be completed safely, "
            "and system_complete only when the instruction is already complete. "
            "Never invent a choice."
            + (" Choose system_llm only if this step needs reading, reasoning or composing that you cannot do from the options." if any(c["id"] == "system_llm" for c in helper) else "")
            + (" Choose system_point only if the spot to click has no listed control (a board, canvas, map or picture): the screen is then scanned and you pick a numbered box. Choose system_drag to draw a shape or line, or to move or resize something." if any(c["id"] == POINT for c in helper) else "")
        ),
    }
    criteria = {c["id"]: c["label"] for c in actions + system_choices() + list(helper)}
    instructions = "Choose exactly one generated action or system choice."
    return ask("action_selection", state, instructions, criteria)


def _group_choices(actions, limit):
    """Build a tree of groups whose branching factor fits the model limit."""
    level = [{"actions": actions[i:i + limit]} for i in range(0, len(actions), limit)]
    while len(level) > 1:
        level = [{"groups": level[i:i + limit]} for i in range(0, len(level), limit)]
    return level[0] if level else {"actions": []}


def _flatten_group(node):
    if "actions" in node:
        return node["actions"]
    return [action for child in node["groups"] for action in _flatten_group(child)]


def _describe_group(node):
    actions = _flatten_group(node)
    labels = [action["label"][:GROUP_LABEL_CHARS] for action in actions[:GROUP_PREVIEW_LABELS]]
    more = f" | +{len(actions) - len(labels)} more" if len(actions) > len(labels) else ""
    return f"{len(actions)} actions: " + " | ".join(labels) + more


def _group_index(choice, group_count):
    prefix = "action_group_"
    if not (isinstance(choice, str) and choice.startswith(prefix)):
        return None
    try:
        index = int(choice.removeprefix(prefix))
    except ValueError:
        return None
    return index if 0 <= index < group_count else None
