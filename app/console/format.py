CHOICE_KINDS = {"window_selection", "action_routing", "action_selection", "text_selection"}
MARKS = {"ok": "✔", "uncertain": "?", "failed": "✘", "blocked": "⏸"}
LABEL_CHARS = 70
LOW_CONFIDENCE = 0.5


def format_event(event):
    """One short log line for a streamed event, or None when it is not worth a line."""
    kind = event["type"]
    if kind == "step_start" and event["kind"] not in CHOICE_KINDS:
        return f"▶ {event['number']} {event['kind']}"
    if kind == "choices":
        counts = ", ".join(f"{count} {name.lower()}" for name, count in event["by_action"].items())
        return f"▶ {event['kind']} · {event['total']} options" + (f" ({counts})" if counts else "")
    if kind == "step_end":
        parts = [f"{MARKS.get(event['status'], '·')} {event['number']} {(event['label'] or event['kind'])[:LABEL_CHARS]}"]
        if event.get("confidence") is not None:
            parts.append(f"{event['confidence']:.2f}" + (" ⚠ low confidence" if event["confidence"] < LOW_CONFIDENCE else ""))
        parts.append(f"{event['duration_ms'] / 1000:.1f}s")
        if event.get("model"):
            parts += [event["model"], f"{_tokens(event['input_tokens'])} tok"]
        return " · ".join(parts)
    if kind == "cursor":
        return f"⌖ {event['label'][:LABEL_CHARS]} ({event['x']}, {event['y']})"
    return None


def format_metrics(metrics):
    """The one-line footer: LLM and decision calls with their models, context, options per step."""
    models = ", ".join(f"{name} {usage['calls']}" + (f" ({usage['fallbacks']} fb)" if usage["fallbacks"] else "")
                       for name, usage in metrics["by_model"].items())
    return (f"LLM {metrics['llm_calls']} · Decision {metrics['decision_calls']} · "
            f"ctx {_tokens(metrics['context_tokens'])} tok · avg {metrics['choices_avg']:g} options/step"
            + (f"\n{models}" if models else ""))


def _tokens(count):
    return f"{count / 1000:.1f}k" if count >= 1000 else str(count)
