from app.observation import observe
from app.selectors import Selector, resolve
from app.windows import match_windows


def evaluate(check, default_window=None):
    """Evaluate one planned success check against the live desktop; returns (passed, evidence).

    Titles change as pages and documents change, so when the named window is not found the
    check falls back to the window the last step acted on."""
    if check.kind == "window_exists":
        titles = [w["title"] for w in match_windows(check.window or check.expected)]
        return bool(titles), f"windows: {titles}" if titles else "no matching window"

    matches = match_windows(check.window)
    window = matches[0] if len(matches) == 1 else default_window
    if window is None:
        return False, f'{len(matches)} windows match "{check.window}"'

    expected = check.expected.lower()
    if check.kind == "title_contains":
        return expected in window["title"].lower(), f'title is "{window["title"]}"'

    snapshot = observe(window["handle"], include_static=True)
    if check.kind == "state_is":
        control = _find(snapshot, check.target)
        state = control.state if control else None
        return bool(state) and expected in state.lower(), f"state is {state!r}"

    control = _find(snapshot, check.target)
    candidates = [control] if control else snapshot.controls
    for item in candidates:
        text = f"{item.name} {item.value or ''}"
        if expected in text.lower():
            return True, f'found "{text.strip()[:80]}"'
    return False, f'no control shows "{check.expected}"'


def _find(snapshot, target):
    if target is None:
        return None
    return resolve(snapshot, Selector(**target.model_dump())).control
