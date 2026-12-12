from dataclasses import dataclass

from app.primitives import wait_for
from app.selectors import Selector
from evals.env import LINKS_PAGE, Env, TaskFailed

EDITOR = Selector(name="Text editor")
BOLD = Selector(name="Bold (Ctrl+B)")


@dataclass
class Task:
    id: str
    description: str
    run: callable  # scripted solution: drives primitives directly, no model
    needs_no: str | None = None  # window title suffix that must not already be open
    opt_in: bool = False  # touches an app that keeps user data, so it only runs on request
    quick: bool = False  # part of the short default run
    instruction: str | None = None  # what an agent is asked to do
    setup: callable = None  # prepares the desktop before the agent starts
    verify: callable = None  # independent check of the outcome, never the agent's own word


def notepad_type_text(env: Env):
    window = env.launch_notepad("type.txt")
    env.act(window, "set_value", EDITOR, text="hello eval")
    env.expect(env.act(window, "read", EDITOR) == "hello eval", "typed text was not read back")


def notepad_bold_idempotent(env: Env):
    window = env.launch_notepad("bold.txt")
    for _ in range(2):
        env.act(window, "set_toggle", BOLD, on=True)
    env.expect(env.state_of(window, BOLD) == "toggle=on", "bold is not on")
    env.act(window, "set_toggle", BOLD, on=False)
    env.expect(env.state_of(window, BOLD) == "toggle=off", "bold is not off")


def notepad_word_wrap(env: Env):
    window = env.launch_notepad("wrap.txt")
    wrap = Selector(name="Word wrap")
    env.act(window, "expand", Selector(name="View"))
    original = env.state_of(window, wrap)
    wanted = original != "toggle=on"
    try:
        env.act(window, "set_toggle", wrap, on=wanted)
        env.expect(env.state_of(window, wrap) == ("toggle=on" if wanted else "toggle=off"), "word wrap did not change")
    finally:
        env.act(window, "set_toggle", wrap, on=original == "toggle=on")


def notepad_save_as(env: Env):
    window = env.launch_notepad("source.txt")
    env.act(window, "set_value", EDITOR, text="saved by eval")
    env.act(window, "expand", Selector(name="File"))
    env.act(window, "invoke", Selector(name="Save as"))
    dialog = env.find_window("Save as")
    target = env.directory / "saved.txt"
    env.act(dialog, "set_value", Selector(name="File name:", control_type="Edit"), text=str(target))
    env.act(dialog, "invoke", Selector(name="Save", control_type="Button"))
    env.expect(wait_for(target.exists, 5), "the file was not created")
    env.expect(target.read_text(encoding="utf-8").strip() == "saved by eval", "file content is wrong")


def open_calculator(env: Env):
    return env.launch("calc.exe", "Calculator")


def open_links_page(env: Env):
    return env.launch_chrome("Eval Links Page")


def display_shows(text):
    def verify(env: Env):
        window = env.find_window("Calculator")
        shown = env.act(window, "read", Selector(name="Display is"))
        env.expect(shown.strip() == f"Display is {text}", f"display shows {shown!r}")
    return verify


def page_title_is(title):
    return lambda env: env.find_window(title, timeout=5)


def calculator_add(env: Env):
    window = open_calculator(env)
    for name in ("Two", "Plus", "Three", "Equals"):
        env.act(window, "invoke", Selector(name=name, control_type="Button"))
    display_shows("5")(env)


def calculator_multiply(env: Env):
    window = open_calculator(env)
    for name in ("Six", "Multiply by", "Seven", "Equals"):
        env.act(window, "invoke", Selector(name=name, control_type="Button"))
    display_shows("42")(env)


def chrome_toggle_checkbox(env: Env):
    window = open_links_page(env)
    env.act(window, "set_toggle", Selector(name="Subscribe"), on=True)
    env.find_window("Subscribed: yes")
    env.act(window, "set_toggle", Selector(name="Subscribe"), on=False)
    env.find_window("Subscribed: no")


def chrome_open_page(env: Env):
    open_links_page(env)


def chrome_second_link(env: Env):
    window = open_links_page(env)
    env.act(window, "invoke", Selector(control_type="Hyperlink", ordinal=2))
    env.find_window("Playing second")


def chrome_type_in_input(env: Env):
    window = open_links_page(env)
    env.act(window, "set_value", Selector(name="Search box"), text="hello")
    env.find_window("Typed: hello")


TASKS = [
    Task("notepad_type_text", "Type into Notepad and read it back", notepad_type_text, "Notepad", opt_in=True),
    Task("notepad_bold_idempotent", "Set Bold on twice, then off", notepad_bold_idempotent, "Notepad", opt_in=True),
    Task("notepad_word_wrap", "Change Word wrap through the View menu and restore it", notepad_word_wrap, "Notepad", opt_in=True),
    Task("notepad_save_as", "Save As through the dialog and check the file", notepad_save_as, "Notepad", opt_in=True),
    Task("calculator_add", "Compute 2 + 3 in Calculator", calculator_add,
         instruction="Compute 2 plus 3 in the calculator", setup=open_calculator, verify=display_shows("5"), quick=True),
    Task("calculator_multiply", "Compute 6 x 7 in Calculator", calculator_multiply,
         instruction="Multiply 6 by 7 in the calculator", setup=open_calculator, verify=display_shows("42")),
    Task("chrome_toggle_checkbox", "Toggle a web page checkbox on and off", chrome_toggle_checkbox,
         instruction="Turn on the Subscribe checkbox on the page", setup=open_links_page,
         verify=page_title_is("Subscribed: yes"), quick=True),
    Task("chrome_open_page", "Open the local links page in Chrome", chrome_open_page,
         instruction=f"Open {LINKS_PAGE.as_uri()} in Chrome", verify=page_title_is("Eval Links Page")),
    Task("chrome_second_link", "Click the second link on a web page", chrome_second_link,
         instruction="Click the second video link on the page", setup=open_links_page,
         verify=page_title_is("Playing second"), quick=True),
    Task("chrome_type_in_input", "Type into a web page input", chrome_type_in_input,
         instruction="Type hello into the search box on the page", setup=open_links_page,
         verify=page_title_is("Typed: hello")),
]
