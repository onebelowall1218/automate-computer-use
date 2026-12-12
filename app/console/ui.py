import queue
import threading
import time
import tkinter as tk
from tkinter import ttk

from app.console import CONSOLE_TITLE
from app.console.format import format_event, format_metrics
from app.console.win32 import foreground_window, make_unobtrusive, restore_foreground, window_handle

WIDTH, HEIGHT, MARGIN = 420, 580, 16
PUMP_MS, FOCUS_MS, TICK_MS = 100, 300, 100
OPTION_ROWS = 5


class ConsoleWindow:
    """A small always-on-top window for starting tasks, following the agent live and answering it."""

    def __init__(self, api):
        self.api = api
        self.events = queue.Queue()
        self.busy = False  # a call or an event stream is open
        self.run_id = None  # set only while a run waits for a human answer
        self.instruction_text = ""
        self.option_ids = []
        self.previous_foreground = None
        self.seq = 0  # last event number seen of the current run
        self.step = None  # (number, kind, start time) of the step in progress
        self.run_started = None

        self.root = tk.Tk()
        self.root.title(CONSOLE_TITLE)
        self.root.attributes("-topmost", True)
        self._place()
        self._build()
        self._set_controls()
        self.root.update_idletasks()
        make_unobtrusive(self.root)

    def run(self):
        self._pump()
        self._tick()
        self._call("Checking for a waiting run…", self._pending_run, after=None)
        self._track_foreground()
        self.root.mainloop()

    def _place(self):
        x = self.root.winfo_screenwidth() - WIDTH - MARGIN
        y = self.root.winfo_screenheight() - HEIGHT - 3 * MARGIN
        self.root.geometry(f"{WIDTH}x{HEIGHT}+{x}+{y}")

    def _build(self):
        frame = ttk.Frame(self.root, padding=10)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="Task").pack(anchor="w")
        self.instruction = ttk.Entry(frame)
        self.instruction.pack(fill="x")
        self.instruction.bind("<Return>", lambda _: self._start())
        row = ttk.Frame(frame)
        row.pack(fill="x", pady=(4, 6))
        self.start_button = ttk.Button(row, text="Start", command=self._start)
        self.start_button.pack(side="right")
        self.steps = tk.Spinbox(row, from_=10, to=1000, increment=10, width=5)
        self.steps.delete(0, "end")
        self.steps.insert(0, "30")
        self.steps.pack(side="right", padx=(0, 6))
        ttk.Label(row, text="Step limit").pack(side="right", padx=(0, 4))

        self.status = ttk.Label(frame, text="Idle - start a task, or wait for a run that needs you", foreground="gray")
        self.status.pack(anchor="w")
        self.timer = ttk.Label(frame, text="", font=("Segoe UI", 10, "bold"))
        self.timer.pack(anchor="w")
        self.prompt = ttk.Label(frame, wraplength=WIDTH - 40, justify="left")
        self.prompt.pack(anchor="w", pady=4)

        self.options = tk.Listbox(frame, height=OPTION_ROWS, exportselection=False)
        self.options.pack(fill="x")
        self.options.bind("<Double-Button-1>", lambda _: self._choose())
        self.choose_button = ttk.Button(frame, text="Choose", command=self._choose)
        self.choose_button.pack(anchor="e", pady=4)

        self.answer = ttk.Entry(frame)
        self.answer.pack(fill="x")
        self.answer.bind("<Return>", lambda _: self._send_text())
        self.send_button = ttk.Button(frame, text="Send", command=self._send_text)
        self.send_button.pack(anchor="e", pady=4)

        self.metrics = ttk.Label(frame, text="", foreground="gray", justify="left", wraplength=WIDTH - 40)
        self.metrics.pack(side="bottom", anchor="w")
        self.log = tk.Text(frame, height=10, state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True)

    def _start(self):
        instruction = self.instruction.get().strip()
        if instruction and not (self.busy or self.run_id):
            self.instruction_text, self.seq = instruction, 0
            self._call("Running…", self.api.start, instruction, int(self.steps.get() or 30), after=0)

    def _choose(self):
        selected = self.options.curselection()
        if selected:
            self._respond(choice_id=self.option_ids[selected[0]])

    def _send_text(self):
        text = self.answer.get().strip()
        if text:
            self._respond(text=text)

    def _respond(self, choice_id=None, text=None):
        self._call("Resuming…", self.api.respond, self.run_id, choice_id, text, after=self.seq)
        if self.busy:
            self._clear_question()
        restore_foreground(self.previous_foreground)

    def _call(self, status, function, *args, after):
        """Make one API call on a thread, then follow the run's events if it started or resumed one."""
        if self.busy:
            return
        self.busy = True
        self.status.config(text=status)
        self._set_controls()
        threading.Thread(target=self._work, args=(function, args, after), daemon=True).start()

    def _work(self, function, args, after):
        try:
            run = function(*args)
            self.events.put(("run", run, after))
            if run and after is not None:
                for event in self.api.stream(run["run_id"], after):
                    self.events.put(("event", event))
        except Exception as error:
            self.events.put(("error", error))
        self.events.put(("closed", None))

    def _pump(self):
        while not self.events.empty():
            kind, *value = self.events.get()
            getattr(self, f"_on_{kind}")(*value)
            self._set_controls()
        self.root.after(PUMP_MS, self._pump)

    def _on_run(self, run, after):
        if after is None:  # the startup check for a run that already waits
            if run:
                self.instruction_text, self.seq = run["instruction"], run["events"]
                self._show(run)
            else:
                self.status.config(text="Idle - start a task")
        elif after == 0:
            self.run_started = time.monotonic()

    def _on_event(self, event):
        self.seq = event["seq"]
        line = format_event(event)
        if line:
            self._log(line)
        if event["type"] == "step_start":
            self.step = (event["number"], event["kind"], time.monotonic())
        elif event["type"] == "step_end":
            self.step = None
            self.metrics.config(text=format_metrics(event["metrics"]))
        elif event["type"] == "status" and event["status"] != "running":
            self.step = None
            self.metrics.config(text=format_metrics(event["metrics"]))
            self._show({**event, "instruction": self.instruction_text})
        elif event["type"] == "status":
            self.status.config(text="Running…")

    def _on_error(self, error):
        self.status.config(text=f"Error: {error}")
        self._log(f"✘ {error}")

    def _on_closed(self, _):
        self.busy = False

    def _pending_run(self):
        runs = self.api.pending()
        return runs[0] if runs else None

    def _track_foreground(self):
        current = foreground_window()
        if current != window_handle(self.root):
            self.previous_foreground = current
        self.root.after(FOCUS_MS, self._track_foreground)

    def _tick(self):
        """Update the running step's timer locally; no server calls."""
        if self.step:
            number, kind, started = self.step
            total = f" · run {time.monotonic() - self.run_started:.0f}s" if self.run_started else ""
            self.timer.config(text=f"▶ {number} {kind}  {time.monotonic() - started:.1f}s{total}")
        elif not self.busy:
            self.timer.config(text="")
        self.root.after(TICK_MS, self._tick)

    def _show(self, run):
        self._clear_question()
        question = run.get("question")
        detail = run.get("message") or (question or {}).get("prompt") or run["instruction"]
        self._log(f"{run['status']}: {detail}")
        self.status.config(text=run["status"])
        if run["status"] != "awaiting_human" or not question:
            return

        self.run_id = run["run_id"]
        self.prompt.config(text=question["prompt"])
        self.option_ids = [option["id"] for option in question["options"]]
        for option in question["options"]:
            self.options.insert("end", option["label"])

    def _clear_question(self):
        self.run_id = None
        self.prompt.config(text="")
        self.option_ids = []
        self._enable(True, self.options, self.answer)
        self.options.delete(0, "end")
        self.answer.delete(0, "end")

    def _set_controls(self):
        """Start is usable only when idle; answering only while a run waits and nothing is in flight."""
        answering = bool(self.run_id) and not self.busy
        self._enable(not (self.busy or self.run_id), self.instruction, self.start_button)
        self._enable(answering, self.options, self.choose_button, self.answer, self.send_button)

    @staticmethod
    def _enable(enabled, *widgets):
        for widget in widgets:
            widget.config(state="normal" if enabled else "disabled")

    def _log(self, line):
        self.log.config(state="normal")
        self.log.insert("end", line + "\n")
        self.log.see("end")
        self.log.config(state="disabled")
