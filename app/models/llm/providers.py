import logging

import requests

from app.config import secret
from app.models.errors import GUARDED_ERRORS, ModelError
from app.models.http import post
from app.models.llm.base import LlmProvider, Reply

logger = logging.getLogger(__name__)

MAX_OUTPUT_TOKENS = 800  # Groq free tier caps output tokens per minute (1000 on qwen3.8-27b)


class OllamaLlm(LlmProvider):
    url = "http://localhost:11434/api/chat"

    def complete(self, messages, schema, images=()):
        messages = [dict(m) for m in messages]
        if images:
            messages[1]["images"] = list(images)
        payload = {"model": self.model, "messages": messages, "stream": False, "think": False,
                   "format": schema.model_json_schema(), "options": {"temperature": 0, "num_ctx": 8192}}
        body = post(self.url, payload)
        return Reply(body["message"]["content"], body.get("prompt_eval_count", 0), body.get("eval_count", 0))


class GroqLlm(LlmProvider):
    url = "https://api.groq.com/openai/v1/chat/completions"

    def complete(self, messages, schema, images=()):
        if images:
            messages = [dict(m) for m in messages]
            messages[1]["content"] = [{"type": "text", "text": messages[1]["content"]}] + [
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image}"}} for image in images]
        payload = {"model": self.model, "messages": messages, "temperature": 0, "max_completion_tokens": MAX_OUTPUT_TOKENS,
                   "response_format": {"type": "json_schema", "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()}}}
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        try:
            body = post(self.url, payload, {"Authorization": f"Bearer {secret('groq_api_key')}"})
        except requests.HTTPError as error:
            failed = _groq_failed_generation(error)
            if failed is None:
                raise
            return Reply(failed)
        usage = body.get("usage", {})
        return Reply(body["choices"][0]["message"]["content"], usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))


class FallbackLlm(LlmProvider):
    """Tries LLM providers in order: the first is the primary, the rest answer when it fails (a rate limit, an outage)."""

    def __init__(self, providers):
        self.providers = list(providers)
        super().__init__(self.providers[0].model)

    def complete(self, messages, schema, images=()):
        errors = []
        for provider in self.providers:
            try:
                reply = provider.complete(messages, schema, images)
            except GUARDED_ERRORS as error:
                errors.append(f"{provider}: {error}")
                logger.warning("llm_fallback failed=%s error=%s", provider, " ".join(str(error).split())[:200])
                continue
            reply.model = str(provider) if provider is not self.providers[0] else ""
            return reply
        raise ModelError("no LLM could answer: " + " | ".join(errors))

    def __str__(self):
        return str(self.providers[0])


def _groq_failed_generation(error):
    """Groq rejects output that breaks the schema; hand the text back so the handler can ask for a repair."""
    try:
        return error.response.json()["error"]["failed_generation"]
    except (AttributeError, ValueError, KeyError, TypeError):
        return None


class GeminiLlm(LlmProvider):
    url = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"

    def complete(self, messages, schema, images=()):
        system, *turns = messages
        contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]} for m in turns]
        contents[0]["parts"] += [{"inline_data": {"mime_type": "image/png", "data": image}} for image in images]
        payload = {"systemInstruction": {"parts": [{"text": system["content"]}]}, "contents": contents,
                   "generationConfig": {"temperature": 0, "responseMimeType": "application/json",
                                        "responseJsonSchema": schema.model_json_schema()}}
        body = post(self.url.format(self.model), payload, {"x-goog-api-key": secret("gemini_api_key")})
        try:
            text = "".join(part.get("text", "") for part in body["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError) as error:
            raise ModelError(f"gemini returned no content: {str(body)[:300]}") from error
        usage = body.get("usageMetadata", {})
        return Reply(text, usage.get("promptTokenCount", 0), usage.get("candidatesTokenCount", 0))
