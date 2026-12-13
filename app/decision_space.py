import hashlib
import re

from app.observation import CLICKABLE_TYPES

# UI Automation pattern -> (choice action, label). "type" needs text, which a second decision picks from the instruction.
ACTION_MAPPING = {
    "invoke": [("invoke", "Invoke control")],
    "toggle": [("turn_on", "Turn on"), ("turn_off", "Turn off")],
    "expand_collapse": [("expand", "Expand control"), ("collapse", "Collapse control")],
    "selection_item": [("select", "Select item")],
    "value": [("type", "Type text into"), ("read", "Read value")],
    "text": [("read", "Read text")],
    "scroll": [("scroll_down", "Scroll down"), ("scroll_up", "Scroll up")],
}
# Pointer-only choices: a control with no pattern can still be clicked, and a field can be sent with Enter.
CLICK_ACTION = ("click", "Click")
SUBMIT_ACTION = ("submit", "Press Enter in")

INPUT_ACTIONS = {"type"}
MAX_TEXT_WORDS = 8
OPEN_APP = "open_app"
# Search words the model may pick from when a task needs an app that is not open; hints, not launch commands.
COMMON_APP_NAMES = ("Calculator", "Notepad", "Paint", "Microsoft Edge", "Google Chrome", "File Explorer", "Word", "Excel",
                    "PowerPoint", "Settings", "Snipping Tool", "Clock", "Photos", "Calendar", "Mail", "Microsoft Store")

LLM_HELP = "system_llm"
SWITCH_WINDOW = "system_window"

SYSTEM_CHOICES = [
    {"id": "system_wait", "action": "wait", "label": "Wait and observe again"},
    {"id": "system_human", "action": "human_handover", "label": "Request human intervention"},
    {"id": "system_complete", "action": "complete", "label": "Task completed"},
]


def system_choices():
    return [{**choice, "control_id": None, "requires_input": False} for choice in SYSTEM_CHOICES]


def build_action_choices(controls, window_id, window_title):
    """One choice per supported action on every visible, enabled control.

    Controls that look the same (type, name, automation id) and offer the same action get an
    occurrence number by screen position, shown in the label, so they can be told apart and found again.
    """
    offers = [(control, pattern, action, label)
              for control in controls if control.get("visible") and control.get("enabled")
              for pattern, action, label in _offers(control)]
    peers = {}
    for control, pattern, _, _ in offers:
        peers.setdefault((_key(control), pattern), []).append(control)
    for group in peers.values():
        group.sort(key=_position)

    choices = []
    for control, pattern, action, label in offers:
        group = peers[(_key(control), pattern)]
        occurrence = next(index for index, peer in enumerate(group, 1) if peer is control)
        name = control.get("name") or control.get("automation_id") or control.get("control_type")
        choices.append({
            # The identity suffix makes the id go stale if the control changes underneath it.
            "id": f"{window_id}_control_{control['id']}_{action}_{_identity(control)}",
            "control_id": control["id"],
            "control_name": control.get("name", ""),
            "control_type": control.get("control_type", ""),
            "automation_id": control.get("automation_id", ""),
            "action": action,
            "label": f"{label}: {name}" + (f" [{occurrence} of {len(group)}]" if len(group) > 1 else ""),
            "occurrence": occurrence if len(group) > 1 else None,
            "requires_input": action in INPUT_ACTIONS,
            "window_id": window_id,
            "window_title": window_title,
        })
    return choices


def _offers(control):
    """(pattern, action, label) for each distinct action a control supports; pattern is None for pointer-only actions."""
    patterns = control.get("supported_patterns", {})
    offered = [(pattern, action, label) for pattern, actions in ACTION_MAPPING.items() if patterns.get(pattern) for action, label in actions]
    if patterns.get("value"):
        offered.append((None, *SUBMIT_ACTION))
    if not any(patterns.get(pattern) for pattern in ACTION_MAPPING) and control.get("control_type") in CLICKABLE_TYPES:
        offered.append((None, *CLICK_ACTION))
    seen = set()
    return [offer for offer in offered if not (offer[1] in seen or seen.add(offer[1]))]


def _key(control):
    return (control.get("control_type"), control.get("name"), control.get("automation_id"))


def _position(control):
    rectangle = control.get("rectangle") or {}
    return (rectangle.get("top", 0), rectangle.get("left", 0))


def llm_help_choices():
    """Offered only while the run may still ask an LLM for advice."""
    label = "This step is too hard for me (needs reading, reasoning or composing). Ask an LLM for advice"
    return [{"id": LLM_HELP, "action": "llm_help", "label": label, "control_id": None, "requires_input": False}]


def switch_choices():
    """Offered only while a kept window skipped the window choice, so the agent can still change window."""
    label = "Choose a different window"
    return [{"id": SWITCH_WINDOW, "action": "switch_window", "label": label, "control_id": None, "requires_input": False}]


def launch_choices():
    """The one way to get a window that is not open yet: open the app from the Start menu."""
    label = "Open an app that is not open yet, from the Start menu"
    return [{"id": OPEN_APP, "action": "open_app", "label": label, "control_id": None, "requires_input": False}]


def text_choices(instruction, limit, hints=()):
    """Candidate texts to type: quoted strings first, then the hints, then every short run of words in the instruction."""
    quoted = re.findall(r"[\"'“”‘’](.+?)[\"'“”‘’]", instruction)
    words = [w.strip(".,;:!?\"'“”‘’") for w in instruction.split()]
    spans = [" ".join(words[i:i + n]) for n in range(1, MAX_TEXT_WORDS + 1) for i in range(len(words) - n + 1)]
    texts = [t for t in dict.fromkeys(quoted + list(hints) + spans) if t][:limit]
    return {f"text_{i}": text for i, text in enumerate(texts)}


def _identity(control):
    text = f"{control.get('control_type')}|{control.get('name')}|{control.get('automation_id')}"
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:6]
