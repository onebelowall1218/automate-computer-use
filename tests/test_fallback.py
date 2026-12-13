import unittest
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from pydantic import BaseModel
import requests

from app.models import Choice, DecisionProvider, FallbackDecision, FallbackLlm, LlmHandler, LlmProvider, ModelError, Reply
from app.models.http import post
from app.models.decision import JevDecision
from app.run_journal import Run

CRITERIA = {"a": "first", "b": "second"}


class Answer(BaseModel):
    text: str = ""


class Stub(DecisionProvider):
    def __init__(self, name, answer=None, error=None, max_choices=255):
        super().__init__(name)
        self.answer, self.error, self.max_choices = answer, error, max_choices

    def choose(self, state, images, instructions, criteria):
        if self.error:
            raise self.error
        return Choice(self.answer, 0.9, model=str(self))


class FallbackTests(unittest.TestCase):
    def ask(self, *providers, criteria=CRITERIA):
        return FallbackDecision(providers).choose({}, [], "pick", criteria)

    def test_primary_answers_without_fallback(self):
        choice = self.ask(Stub("one", "a"), Stub("two", "b"))
        self.assertEqual((choice.choice, choice.fallback), ("a", False))

    def test_next_model_answers_and_is_logged(self):
        limit = requests.HTTPError("429 rate limit")
        with self.assertLogs("app.models.decision.base", "WARNING") as logs:
            choice = self.ask(Stub("one", error=limit), Stub("two", error=ModelError("bad")), Stub("three", "b"))
        self.assertEqual((choice.choice, choice.fallback), ("b", True))
        self.assertIn("decision_fallback failed=stub:one", logs.output[0])
        self.assertIn("decision_fallback_used model=stub:three", logs.output[-1])

    def test_model_with_too_few_options_is_skipped(self):
        choice = self.ask(Stub("one", error=ModelError("down")), Stub("small", "a", max_choices=1), Stub("big", "b"))
        self.assertEqual(choice.choice, "b")

    def test_all_failing_raises(self):
        with self.assertRaises(ModelError):
            self.ask(Stub("one", error=ModelError("x")), Stub("two", error=RuntimeError("no key")))


class LlmStub(LlmProvider):
    def __init__(self, name, text=None, error=None):
        super().__init__(name)
        self.text, self.error = text, error

    def complete(self, messages, schema, images=()):
        if self.error:
            raise self.error
        return Reply(self.text, 3, 1)


class LlmFallbackTests(unittest.TestCase):
    def ask(self, *providers):
        return LlmHandler(FallbackLlm(providers)).ask_json(Answer, "sys", "user")

    def test_the_next_llm_answers_when_the_primary_is_rate_limited_and_is_named(self):
        result = self.ask(LlmStub("groq", error=requests.HTTPError("429")), LlmStub("gemini", '{"text": "hi"}'))
        self.assertEqual((result.value.text, result.model), ("hi", "llmstub:gemini"))
        self.assertEqual(self.ask(LlmStub("groq", '{"text": "hi"}'), LlmStub("gemini", '{"text": "no"}')).model, "llmstub:groq")

    def test_all_llms_failing_raises(self):
        with self.assertRaises(ModelError):
            self.ask(LlmStub("a", error=ModelError("x")), LlmStub("b", error=requests.HTTPError("429")))


class RateLimitTests(unittest.TestCase):
    def limited(self, retry_after):
        return MagicMock(ok=False, status_code=429, headers={"retry-after": retry_after}, text="limit")

    def test_a_short_limit_is_retried_once_and_a_daily_one_fails_at_once(self):
        ok = MagicMock(ok=True, status_code=200, headers={}, json=MagicMock(return_value={"a": 1}))
        with patch("app.models.http.requests.post", side_effect=[self.limited("5"), ok]) as sent, patch("app.models.http.time.sleep") as sleep:
            self.assertEqual(post("u", {}), {"a": 1})
        self.assertEqual((sent.call_count, sleep.call_count), (2, 1))
        with patch("app.models.http.requests.post", return_value=self.limited("1560")) as sent, patch("app.models.http.time.sleep") as sleep:
            with self.assertRaises(requests.HTTPError):
                post("u", {})
        self.assertEqual((sent.call_count, sleep.call_count), (1, 0))


class JevTests(unittest.TestCase):
    def test_request_shape_and_usage(self):
        body = {"answers": {"next_action": {"choice": "a", "confidence": 0.8}}, "usage": {"input_tokens": 120}}
        with patch("app.models.decision.providers.post", return_value=body) as post, \
                patch("app.models.decision.providers.secret", return_value="key"):
            choice = JevDecision("jev-latest").choose({"instruction": "x"}, ["PNG64"], "pick", CRITERIA)
        url, payload, headers = post.call_args.args
        (ref, asset), = payload["assets"].items()
        self.assertEqual(payload["state"]["screenshots"], [ref])
        self.assertEqual(asset, {"type": "image", "format": "png", "data_base64": "PNG64"})
        self.assertEqual(headers["TypeSafe-Danger-Zone-Images"], "true")
        self.assertEqual((choice.prompt_tokens, choice.model), (120, "jev:jev-latest"))


class MetricsTests(unittest.TestCase):
    def test_counts_calls_tokens_and_fallbacks(self):
        with TemporaryDirectory() as root:
            run = Run("task", root=root)
            for kind, model, tokens, fallback in [("action_selection", "jev:x", 100, True), ("plan", "groq:y", 50, False), ("execute", None, 0, False)]:
                with run.step(kind) as step:
                    step.model, step.input_tokens, step.fallback = model, tokens, fallback
            metrics = run.metrics()
        self.assertEqual((metrics["decision_calls"], metrics["llm_calls"], metrics["input_tokens"], metrics["fallbacks"]), (1, 1, 150, 1))


if __name__ == "__main__":
    unittest.main()
