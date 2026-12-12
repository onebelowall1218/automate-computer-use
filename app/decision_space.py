import hashlib
import re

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
CLICKABLE_TYPES = {"Button", "ListItem", "MenuItem", "TabItem", "Hyperlink", "CheckBox", "RadioButton", "ComboBox", "Edit", "SplitButton"}
CLICK_ACTION = ("click", "Click")
SUBMIT_ACTION = ("submit", "Press Enter in")

INPUT_ACTIONS = {"type"}
MAX_TEXT_WORDS = 8
OPEN_APP = "open_app"
# Search words the model may pick from when a task needs an app that is not open; hints, not launch commands.
COMMON_APP_NAMES = ("Calculator", "Notepad", "Paint", "Microsoft Edge", "Google Chrome", "File Explorer", "Word", "Excel",
                    "PowerPoint", "Settings", "Snipping Tool", "Clock", "Photos", "Calendar", "Mail", "Microsoft Store")

SYSTEM_CHOICES = [
    {"id": "system_wait", "action": "wait", "label": "Wait and observe again"},
    {"id": "system_human", "action": "human_handover", "label": "Request human intervention"},
    {"id": "system_complete", "action": "complete", "label": "Task completed"},
]


def system_choices():
    return [{**choice, "control_id": None, "requires_input": False} for choice in SYSTEM_CHOICES]


def build_action_choices(controls, window_id, window_title):
    """One choice per supported action on every visible, enabled control."""
    choices = []
    for control in controls:
        if not (control.get("visible") and control.get("enabled")):
            continue
        patterns = control.get("supported_patterns", {})
        name = control.get("name") or control.get("automation_id") or control.get("control_type")
        identity = _identity(control)

        seen = set()
        extra = [SUBMIT_ACTION] if patterns.get("value") else []
        if not any(patterns.get(pattern) for pattern in ACTION_MAPPING) and control.get("control_type") in CLICKABLE_TYPES:
            extra.append(CLICK_ACTION)
        for pattern, actions in [*((p, a) for p, a in ACTION_MAPPING.items() if patterns.get(p)), ("pointer", extra)]:
            for action, label in actions:
                if action in seen:
                    continue
                seen.add(action)
                choices.append({
                    # The identity suffix makes the id go stale if the control changes underneath it.
                    "id": f"{window_id}_control_{control['id']}_{action}_{identity}",
                    "control_id": control["id"],
                    "control_name": control.get("name", ""),
                    "control_type": control.get("control_type", ""),
                    "automation_id": control.get("automation_id", ""),
                    "action": action,
                    "label": f"{label}: {name}",
                    "requires_input": action in INPUT_ACTIONS,
                    "window_id": window_id,
                    "window_title": window_title,
                })
    return choices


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
