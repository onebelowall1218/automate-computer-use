import os
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


def load_env(path=ENV_FILE):
    """Read KEY=value lines into os.environ without overriding values already set."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.strip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def secret(name):
    load_env()
    value = os.environ.get(name) or os.environ.get(name.upper())
    if not value:
        raise RuntimeError(f"{name} is not set in .env")
    return value


def demo_mode():
    """DEMO_MODE=1: the overlay and console show up in screen recordings (otherwise they are hidden from every capture) and clicks are highlighted."""
    load_env()
    return os.environ.get("DEMO_MODE", "0") == "1"


def highlight_ms():
    """How long the chosen element is outlined before a click or drag (HIGHLIGHT_MS; 400 in demo mode, else off)."""
    load_env()
    try:
        return max(0, int(os.environ.get("HIGHLIGHT_MS", "")))
    except ValueError:
        return 400 if demo_mode() else 0
