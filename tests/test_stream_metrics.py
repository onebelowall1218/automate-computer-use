import unittest
from tempfile import TemporaryDirectory

from app.console.format import format_event, format_metrics
from app.run_journal import Run


def run_with_steps(root):
    run = Run("task", root=root)
    with run.step("window_selection") as step:
        step.model, step.input_tokens, step.choices = "gemini:g1", 1200, 6
    with run.step("action_selection") as step:
        step.model, step.input_tokens, step.choices, step.fallback = "jev:j1", 800, 20, True
    with run.step("plan") as step:
        step.model, step.input_tokens, step.output_tokens = "groq:q", 300, 50
    with run.step("execute"):
        pass
    return run


class StreamMetricsTests(unittest.TestCase):
    def test_steps_stream_start_then_end_with_metrics(self):
        with TemporaryDirectory() as root:
            run = run_with_steps(root)
        types = [(event["type"], event["number"]) for event in run.events]
        self.assertEqual(types[:4], [("step_start", 1), ("step_end", 1), ("step_start", 2), ("step_end", 2)])
        self.assertEqual(run.events[1]["metrics"]["decision_calls"], 1)
        self.assertEqual([event["seq"] for event in run.events], list(range(1, len(run.events) + 1)))

    def test_events_after_replays_only_newer_events(self):
        with TemporaryDirectory() as root:
            run = run_with_steps(root)
        self.assertEqual(run.events_after(len(run.events) - 1)[0]["seq"], len(run.events))
        self.assertEqual(run.events_after(len(run.events), timeout=0.01), [])

    def test_metrics_split_by_model_with_context_and_options(self):
        with TemporaryDirectory() as root:
            metrics = run_with_steps(root).metrics()
        self.assertEqual((metrics["decision_calls"], metrics["llm_calls"], metrics["fallbacks"]), (2, 1, 1))
        self.assertEqual(metrics["context_tokens"], 1200 + 800 + 300 + 50)
        self.assertEqual((metrics["choices_avg"], metrics["choices_max"]), (13, 20))
        self.assertEqual(metrics["by_model"]["jev:j1"]["fallbacks"], 1)
        self.assertEqual(metrics["by_model"]["groq:q"]["calls"], 1)

    def test_console_lines_stay_short(self):
        choices = {"type": "choices", "kind": "action_selection", "total": 24, "by_action": {"Invoke control": 14, "Type text into": 2}}
        self.assertEqual(format_event(choices), "▶ [System 1A] action_selection · 24 options (14 invoke control, 2 type text into)")
        end = {"type": "step_end", "number": 3, "kind": "action_selection", "status": "ok", "label": "Invoke control: Seven",
               "confidence": 0.93, "duration_ms": 1800, "model": "gemini:g1", "input_tokens": 2100}
        self.assertEqual(format_event(end), "✔ [System 1A] 3 Invoke control: Seven · 0.93 · 1.8s · gemini:g1 · 2.1k tok")
        self.assertIsNone(format_event({"type": "status", "status": "running"}))

    def test_footer_lists_models(self):
        with TemporaryDirectory() as root:
            footer = format_metrics(run_with_steps(root).metrics())
        self.assertIn("LLM 1 · Decision 2", footer)
        self.assertIn("jev:j1 1 (1 fb)", footer)
        self.assertIn("System 1A 2 · System 2 1", footer)

    def test_metrics_split_by_level(self):
        with TemporaryDirectory() as root:
            metrics = run_with_steps(root).metrics()
        self.assertEqual({level: usage["calls"] for level, usage in metrics["by_level"].items()}, {"1A": 2, "2": 1})
        self.assertEqual(metrics["by_level"]["2"]["output_tokens"], 50)


if __name__ == "__main__":
    unittest.main()
