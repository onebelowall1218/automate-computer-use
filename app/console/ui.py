import queue
import threading
import tkinter as tk
from tkinter import ttk

from app.console import CONSOLE_TITLE
from app.console.win32 import foreground_window, make_unobtrusive, restore_foreground, window_handle

WIDTH, HEIGHT, MARGIN = 380, 440, 16
POLL_MS, PUMP_MS, FOCUS_MS = 2000, 100, 300
LABEL_CHARS = 55


class ConsoleWindow:
    """A small always-on-top window for starting tasks and answering the agent."""

    def __init__(self, api):
        self.api = api
        self.events = queue.Queue()
        self.busy = False
        self.polling = False
        self.run_id = None
        self.previous_foreground = None

        self.root = tk.Tk()
        self.root.title(CONSOLE_TITLE)
        self.root.attributes("-topmost", True)
        self._place()
        self._build()
        self.root.update_idletasks()
        make_unobtrusive(self.root)

    def run(self):
        self._pump()
        self._poll()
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
        self.start_button = ttk.Button(frame, text="Start", command=self._start)
        self.start_button.pack(anchor="e", pady=(4, 10))

        self.status = ttk.Label(frame, text="Idle - start a task, or wait for a run that needs you", foreground="gray")
        self.status.pack(anchor="w")
        self.prompt = ttk.Label(frame, wraplength=WIDTH - 40, justify="left")
        self.prompt.pack(anchor="w", pady=6)
        self.options = ttk.Frame(frame)
        self.options.pack(fill="x")

        self.answer = ttk.Entry(frame, state="disabled")
        self.answer.pack(fill="x", pady=(8, 0))
        self.answer.bind("<Return>", lambda _: self._send_text())
        self.send_button = ttk.Button(frame, text="Send", command=self._send_text, state="disabled")
        self.send_button.pack(anchor="e", pady=4)

        self.log = tk.Text(frame, height=8, state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True)

    def _start(self):
        instruction = self.instruction.get().strip()
        if instruction and not self.busy:
            self._call("Running…", self.api.start, instruction)

    def _send_text(self):
        text = self.answer.get().strip()
        if text:
            self._respond(text=text)

    def _respond(self, choice_id=None, text=None):
        self._call("Resuming…", self.api.respond, self.run_id, choice_id, text)
        restore_foreground(self.previous_foreground)

    def _call(self, status, function, *args):
        if self.busy:
            return
        self.busy = True
        self.status.config(text=status)
        threading.Thread(target=self._work, args=(function, args), daemon=True).start()

    def _work(self, function, args):
        try:
            self.events.put(("result", function(*args)))
        except Exception as error:
            self.events.put(("error", error))

    def _pump(self):
        while not self.events.empty():
            kind, value = self.events.get()
            if kind == "pending":
                self.polling = False
                if not (self.busy or self.run_id) and value:
                    self._show(value[0])
                continue
            self.busy = False
            if kind == "error":
                self.status.config(text=f"Error: {value}")
            else:
                self._show(value)
        self.root.after(PUMP_MS, self._pump)

    def _poll(self):
        if not (self.polling or self.busy or self.run_id):
            self.polling = True
            threading.Thread(target=self._fetch_pending, daemon=True).start()
        self.root.after(POLL_MS, self._poll)

    def _fetch_pending(self):
        try:
            self.events.put(("pending", self.api.pending()))
        except Exception:
            self.events.put(("pending", []))

    def _track_foreground(self):
        current = foreground_window()
        if current != window_handle(self.root):
            self.previous_foreground = current
        self.root.after(FOCUS_MS, self._track_foreground)

    def _show(self, run):
        self._clear_question()
        question = run.get("question")
        detail = run.get("message") or (question or {}).get("prompt") or run["instruction"]
        self._log(f"{run['status']}: {detail}")
        self.status.config(text=run["status"])
        if run["status"] != "awaiting_human" or not question:
            self.run_id = None
            return

        self.run_id = run["run_id"]
        self.prompt.config(text=question["prompt"])
        for option in question["options"]:
            ttk.Button(
                self.options, text=option["label"][:LABEL_CHARS],
                command=lambda choice=option["id"]: self._respond(choice_id=choice),
            ).pack(fill="x", pady=1)
        self.answer.config(state="normal")
        self.send_button.config(state="normal")

    def _clear_question(self):
        self.prompt.config(text="")
        for button in self.options.winfo_children():
            button.destroy()
        self.answer.delete(0, "end")
        self.answer.config(state="disabled")
        self.send_button.config(state="disabled")

    def _log(self, line):
        self.log.config(state="normal")
        self.log.insert("end", line + "\n")
        self.log.see("end")
        self.log.config(state="disabled")
