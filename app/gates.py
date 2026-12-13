import logging
import re

from pydantic import BaseModel, Field

from app.decision_engine import ask_choice
from app.models import planner_llm
from app.models.errors import GUARDED_ERRORS, ModelError
from app.observation import observe, render
from app.screen import capture_png, encode_for_model
from app.windows import SHELL_CLASSES, get_open_windows

logger = logging.getLogger(__name__)

MIN_LLM_HELPS = 3  # per run; longer runs get one more per 10 steps
ADVICE_DECISIONS = 8  # how many following decisions see an LLM's advice (a board move takes several)
SCREEN_TEXT_CHARS = 2000
MAX_OUTLINE_STEPS = 6

START_OPTIONS = {
    "no_outline": "Simple on-screen steps. No LLM needed.",
    "llm_outline": "Several dependent parts or reasoning are needed. An LLM should plan the steps first.",
}
END_OPTIONS = {
    "answer_none": "An action task. Nothing to report back.",
    "answer_yes_no": "The task asks a yes/no question about what is on screen.",
    "answer_llm": "The answer must be written in words (a summary, a list or an explanation). Ask an LLM to write it.",
}
ANSWERS = {
    "answer_yes": "Yes",
    "answer_no": "No",
    "answer_unknown": "I could not tell from the screen.",
}
NO_ANSWER_MESSAGE = "Done."
OPTION_ID = re.compile(r"\b(?:win_\w+|system_\w+|answer_\w+|text_\d+|m\d+|no_outline|llm_outline)\b")  # ids the decision model is offered

OUTLINE_SYSTEM = (f"Reply with JSON {{\"steps\": [...]}}: at most {MAX_OUTLINE_STEPS} short steps, in order, a person would take on a Windows "
                  "desktop to do the task. No explanations.")
HELP_SYSTEM = ("Reply with JSON {\"advice\": ...}: one or two sentences telling a simple decision model what to do next "
               "(what to look at, what to click or type). Use the screenshot and the window text. Do not list options. "
               "On a board, canvas or picture, say exactly where the next click goes: what is there and where on the screenshot it is "
               "(left/centre/right, top/middle/bottom), whose turn it is, and if a click was just made, where the second click goes.")
ANSWER_SYSTEM = ("Reply with JSON {\"text\": ...}: answer the task's question in a few plain sentences, using only the screenshot "
                 "and the window text. Say so if the screen does not show the answer.")


class AnswerUnavailable(Exception):
    """The task needs a written answer and no LLM could write it."""


class Outline(BaseModel):
    steps: list[str] = Field(default_factory=list)


class Advice(BaseModel):
    advice: str = ""


class Answer(BaseModel):
    text: str = ""


def start_gate(session):
    """The decision model decides whether an LLM must plan first; if so the LLM outline guides every later decision."""
    state = {"instruction": session.instruction, "open_windows": _titles(),
             "selection_guidance": "Choose llm_outline only if the task has several dependent parts or needs reasoning. Most tasks need no_outline."}
    choice, _ = ask_choice(session.run, session.decider, _screen(), "start_gate", state,
                           "Decide whether an LLM must plan this task first.", START_OPTIONS)
    if choice == "llm_outline":
        session.outline = _ask_llm(session, "outline", Outline, OUTLINE_SYSTEM,
                                   f"Task: {session.instruction}\nOpen windows: {_titles()}",
                                   lambda value: [_plain(step) for step in value.steps[:MAX_OUTLINE_STEPS]]) or []


def llm_help(session, window):
    """The decision model found this step too hard: an LLM gives advice in words, the decision model still chooses."""
    user = (f"Task: {session.instruction}\nOutline: {session.outline}\nDone so far: {session.run.history()}\n"
            f"Window text:\n{_screen_text(window)}")
    advice = _ask_llm(session, "llm_help", Advice, HELP_SYSTEM, user, lambda value: _plain(value.advice), [_screen()])
    session.llm_helps += 1
    if advice:
        session.advice, session.advice_left = advice, ADVICE_DECISIONS
    else:
        session.llm_help_failed = True


def end_gate(session):
    """The decision model decides what to report back (and whether an LLM must write it); returns the final message."""
    image, text = _screen(), _screen_text(session.last_window)
    state = {"instruction": session.instruction, "previous_actions_and_observations": session.run.history(), "window_text": text,
             "selection_guidance": "Choose what the task needs reported back. A question about the screen needs an answer, an action does not."}
    choice, _ = ask_choice(session.run, session.decider, image, "end_gate", state, "Decide what to report back.", END_OPTIONS)
    if choice == "answer_yes_no":
        answer, _ = ask_choice(session.run, session.decider, image, "answer_selection", state, "Answer the task's yes/no question.", ANSWERS)
        return ANSWERS[answer]
    if choice == "answer_llm":
        user = f"Task: {session.instruction}\nDone so far: {session.run.history()}\nWindow text:\n{text}"
        answer = _ask_llm(session, "answer", Answer, ANSWER_SYSTEM, user, lambda value: value.text.strip(), [image])
        if not answer:
            raise AnswerUnavailable("The task needs a written answer, but no LLM could write it (rate limit or outage).")
        return answer
    return NO_ANSWER_MESSAGE


def _ask_llm(session, kind, schema, system, user, extract, images=()):
    """One recorded LLM call; None when the LLM is unavailable, so a missing LLM never fails the run."""
    try:
        with session.run.step(kind) as step:
            result = planner_llm().ask_json(schema, system, user, images)
            step.model, step.input_tokens, step.output_tokens = result.model or None, result.prompt_tokens, result.output_tokens
            value = extract(result.value)
            step.label = str(value)[:80]
    except GUARDED_ERRORS as error:
        logger.warning("llm_unavailable kind=%s error=%s", kind, " ".join(str(error).split())[:200])
        return None
    return value


def _plain(text):
    """LLM text for the decision model: words only, never an option id it could answer with instead of choosing."""
    return " ".join(OPTION_ID.sub("", text).split())


def _screen():
    return encode_for_model(capture_png())


def _titles():
    return [w["title"] for w in get_open_windows() if w["class_name"] not in SHELL_CLASSES][:15]


def _screen_text(window):
    """The text controls of a window, as evidence for a decision or an answer."""
    if not window:
        return ""
    try:
        return render(observe(window["handle"], include_static=True), refs=False)[:SCREEN_TEXT_CHARS]
    except Exception as error:
        logger.warning("screen_text_failed error=%s", error)
        return ""
