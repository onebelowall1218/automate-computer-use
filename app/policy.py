import re

SAFE_PRIMITIVES = {"read", "scroll"}
RISKY_WORDS = (
    "close", "delete", "remove", "uninstall", "erase", "format", "send", "pay",
    "purchase", "buy", "install", "download", "submit", "sign out", "log out", "shut down", "restart",
)
RISKY_PATTERN = re.compile(r"\b(" + "|".join(RISKY_WORDS) + r")\b", re.IGNORECASE)


def needs_human(primitive_name, control):
    """Return the reason a human must approve this action, or None if it may run."""
    if primitive_name in SAFE_PRIMITIVES:
        return None
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", f"{control.name} {control.automation_id}")
    match = RISKY_PATTERN.search(text)
    if match:
        return f'"{control.name or control.automation_id}" looks risky ("{match.group(1)}")'
    return None
