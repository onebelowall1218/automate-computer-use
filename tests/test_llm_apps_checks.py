import json
import unittest
from unittest.mock import patch, MagicMock

from app.checks import evaluate
from app.models import LlmHandler, LlmProvider, ModelError, Reply, create_decider, create_llm, fast_vision_llm
from app.planner import Check, Plan, Target, build_prompt
from tests.helpers import make_window

GOOD = json.dumps({"status": "done"})


class FakeProvider(LlmProvider):
    def __init__(self, *texts):
        super().__init__("m")
        self.texts, self.sent = list(texts), []

    def complete(self, messages, schema, images=()):
        self.sent.append(messages)
        return Reply(self.texts.pop(0), 10, 5)


def http_reply(body):
    return MagicMock(ok=True, status_code=200, json=MagicMock(return_value=body))


class LlmHandlerTests(unittest.TestCase):
    def test_valid_reply_is_parsed_with_token_counts(self):
        result = LlmHandler(FakeProvider(GOOD)).ask_json(Plan, "sys", "user")
        self.assertEqual((result.value.status, result.prompt_tokens, result.output_tokens, result.repaired), ("done", 10, 5, False))

    def test_invalid_reply_gets_one_repair_with_the_error(self):
        provider = FakeProvider('{"status": "bogus"}', GOOD)
        result = LlmHandler(provider).ask_json(Plan, "sys", "user")
        self.assertEqual((result.repaired, result.prompt_tokens), (True, 20))
        self.assertIn("invalid", provider.sent[-1][-1]["content"])

    def test_two_invalid_replies_raise(self):
        with self.assertRaises(ModelError):
            LlmHandler(FakeProvider("not json", "not json")).ask_json(Plan, "sys", "user")

    def test_specs_pick_providers(self):
        self.assertEqual(str(create_llm("groq:openai/gpt-oss-20b").provider), "groq:openai/gpt-oss-20b")
        self.assertEqual(str(create_llm("qwen3.5:2b").provider), "ollama:qwen3.5:2b")

    def test_groq_and_gemini_payloads(self):
        groq = {"choices": [{"message": {"content": GOOD}}], "usage": {"prompt_tokens": 3}}
        gemini = {"candidates": [{"content": {"parts": [{"text": GOOD}]}}]}
        with patch("app.models.llm.providers.secret", return_value="k"), \
             patch("app.models.http.requests.post", side_effect=[http_reply(groq), http_reply(gemini)]) as post:
            create_llm("groq:g").ask_json(Plan, "sys", "user", ["img"])
            create_llm("gemini:f").ask_json(Plan, "sys", "user", ["img"])
        groq_payload, gemini_payload = (call.kwargs["json"] for call in post.call_args_list)
        self.assertIn("status", groq_payload["response_format"]["json_schema"]["schema"]["properties"])
        self.assertEqual(groq_payload["messages"][1]["content"][1]["image_url"]["url"], "data:image/png;base64,img")
        self.assertEqual(gemini_payload["contents"][0]["parts"][1]["inline_data"]["data"], "img")
        self.assertIn("status", gemini_payload["generationConfig"]["responseJsonSchema"]["properties"])


    def test_the_vision_llm_answers_without_thinking_and_other_llms_are_unchanged(self):
        groq = {"choices": [{"message": {"content": GOOD}}], "usage": {"prompt_tokens": 3}}
        with patch("app.models.llm.providers.secret", return_value="k"), patch.dict("os.environ", {"FAST_VISION_MODEL": "groq:v"}), \
             patch("app.models.http.requests.post", return_value=http_reply(groq)) as post:
            fast_vision_llm().ask_json(Plan, "sys", "user", ["img"])
            create_llm("groq:p").ask_json(Plan, "sys", "user")
        vision, other = (call.kwargs["json"] for call in post.call_args_list)
        self.assertEqual(vision["reasoning_effort"], "none")
        self.assertNotIn("reasoning_effort", other)


class DecisionProviderTests(unittest.TestCase):
    CRITERIA = {"a": "Option A", "b": "Option B"}

    def choose(self, spec, answer):
        body = {"answers": {"next_action": {"choice": answer, "confidence": 0.8, "probabilities": {"a": 0.2, "b": 0.8}}}}
        with patch("app.models.decision.providers.secret", return_value="k"), \
             patch("app.models.http.requests.post", return_value=http_reply(body)) as post:
            return create_decider(spec).choose({"goal": "x"}, ["img"], "Pick one", self.CRITERIA), post.call_args

    def test_gemini_sends_image_parts_and_returns_the_choice(self):
        choice, call = self.choose("gemini:gemini-decision-1", "b")
        payload = call.kwargs["json"]
        self.assertEqual((choice.choice, choice.probabilities["b"]), ("b", 0.8))
        self.assertEqual(payload["input"][1], {"type": "image", "data": "img", "mime_type": "image/png"})
        self.assertEqual(payload["questions"]["next_action"]["criteria"], self.CRITERIA)
        self.assertEqual(call.kwargs["headers"], {"x-goog-api-key": "k"})

    def test_ollama_sends_state_and_images(self):
        _, call = self.choose("ollama:d3:2b", "a")
        self.assertTrue(call.args[0].endswith("/v1/systemone"))
        self.assertEqual((call.kwargs["json"]["model"], call.kwargs["json"]["images"]), ("d3:2b", ["img"]))

    def test_a_choice_outside_the_criteria_raises(self):
        with self.assertRaises(ModelError):
            self.choose("gemini:gemini-decision-1", "made_up")

class PromptTests(unittest.TestCase):
    def test_prompt_has_goal_windows_observation_and_progress_but_no_image(self):
        system, user = build_prompt("Add 2 and 3", ["Calculator"], {"Calculator": 'Button "Two"'}, ["invoke Two [ok]"])
        for text in ["Add 2 and 3", "- Calculator", 'Button "Two"', "invoke Two [ok]"]:
            self.assertIn(text, user)
        self.assertIn("launch opens an app from the Start menu", system)


class ChecksTests(unittest.TestCase):
    def test_title_and_fallback_to_the_default_window(self):
        window = {**make_window(title="Subscribed: yes - Chrome"), "handle": 5}
        check = Check(kind="title_contains", window="Eval Links Page", expected="subscribed")
        with patch("app.checks.match_windows", return_value=[]):
            self.assertTrue(evaluate(check, window)[0])
            self.assertFalse(evaluate(check, None)[0])

    def test_value_contains_scans_all_controls_when_no_target(self):
        controls = [MagicMock(name_="x", value=None), MagicMock(value="hello")]
        controls[0].name, controls[1].name = "Search", "Typed"
        snapshot = MagicMock(controls=controls)
        window = {**make_window(title="Page"), "handle": 5}
        check = Check(kind="value_contains", expected="hello")
        with patch("app.checks.match_windows", return_value=[]), patch("app.checks.observe", return_value=snapshot):
            self.assertTrue(evaluate(check, window)[0])
            self.assertFalse(evaluate(Check(kind="value_contains", expected="nope"), window)[0])


if __name__ == "__main__":
    unittest.main()
