from io import BytesIO
from types import SimpleNamespace

from PIL import Image

from app.models import Choice, DecisionProvider
from app.windows import make_window_id


def png_bytes():
    buffer = BytesIO()
    Image.new("RGB", (4, 4)).save(buffer, format="PNG")
    return buffer.getvalue()


def make_window(hwnd=101, title="Notepad", process_id=7):
    return {
        "window_id": make_window_id(hwnd, process_id),
        "handle": hwnd,
        "title": title,
        "class_name": "Notepad",
        "process_id": process_id,
        "rectangle": {},
    }


def make_control(index=0, name="Bold (Ctrl+B)"):
    return {
        "id": index,
        "name": name,
        "control_type": "Button",
        "visible": True,
        "enabled": True,
        "supported_patterns": {"toggle": True},
    }


def make_discovery(window, controls):
    return {"window": window["title"], "window_id": window["window_id"],
            "handle": window["handle"], "controls": controls}


class FakeDecider(DecisionProvider):
    """Answers queued choices and records each request's state and criteria."""

    def __init__(self, *choices, max_choices=255):
        super().__init__("fake")
        self.choices, self.calls, self.max_choices = list(choices), [], max_choices

    def choose(self, state, images, instructions, criteria):
        self.calls.append({"state": state, "choices": criteria})
        return Choice(self.choices.pop(0), 0.9)


class FakeElement:
    """Stands in for a pywinauto UIA element; unsupported patterns raise like the real thing."""

    def __init__(self, name="", automation_id="", control_type="Button", visible=True,
                 enabled=True, rect=(0, 0, 10, 10), **patterns):
        self.element_info = SimpleNamespace(
            name=name, automation_id=automation_id, control_type=control_type,
            rectangle=SimpleNamespace(left=rect[0], top=rect[1], right=rect[2], bottom=rect[3]),
        )
        self._visible, self._enabled = visible, enabled
        self.calls = []
        self._patterns = {}
        if "toggle" in patterns:
            self._patterns["toggle"] = self._toggle(patterns["toggle"])
        if "value" in patterns:
            self._patterns["value"] = self._value(patterns["value"])
        if "selection_item" in patterns:
            self._patterns["selection_item"] = self._selection(patterns["selection_item"])
        if patterns.get("invoke"):
            self._patterns["invoke"] = SimpleNamespace(Invoke=lambda: self.calls.append("invoke"))
        if "text" in patterns:
            text = patterns["text"]
            self._patterns["text"] = SimpleNamespace(
                DocumentRange=SimpleNamespace(GetText=lambda limit: text))

    def is_visible(self):
        return self._visible

    def is_enabled(self):
        return self._enabled

    def __getattr__(self, name):
        if name.startswith("iface_"):
            pattern = self._patterns.get(name.removeprefix("iface_"))
            if pattern is None:
                raise AttributeError(name)
            return pattern
        raise AttributeError(name)

    def _toggle(self, state):
        pattern = SimpleNamespace(CurrentToggleState=state)

        def toggle():
            pattern.CurrentToggleState = 1 - pattern.CurrentToggleState
            self.calls.append("toggle")

        pattern.Toggle = toggle
        return pattern

    def _value(self, value):
        pattern = SimpleNamespace(CurrentValue=value)

        def set_value(text):
            pattern.CurrentValue = text
            self.calls.append(f"set_value:{text}")

        pattern.SetValue = set_value
        return pattern

    def _selection(self, selected):
        pattern = SimpleNamespace(CurrentIsSelected=selected)

        def select():
            pattern.CurrentIsSelected = True
            self.calls.append("select")

        pattern.Select = select
        return pattern
