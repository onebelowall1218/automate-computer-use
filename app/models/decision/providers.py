import json

from app.config import secret
from app.models.decision.base import ChoiceApi
from app.models.http import post


class OllamaDecision(ChoiceApi):
    """Local decision model served by Ollama's /v1/systemone (e.g. d3:2b)."""
    url = "http://localhost:11434/v1/systemone"
    max_choices = 26

    def _send(self, state, images, questions):
        payload = {"model": self.model, "state": json.dumps(state, ensure_ascii=False), "images": list(images), "questions": questions}
        return post(self.url, payload)


class GeminiDecision(ChoiceApi):
    """Gemini decisions API (e.g. gemini-decision-1); images go in input as parts."""
    url = "https://generativelanguage.googleapis.com/v1beta/decisions"
    max_choices = 255

    def _send(self, state, images, questions):
        parts = [{"type": "text", "text": json.dumps(state, ensure_ascii=False)}]
        parts += [{"type": "image", "data": image, "mime_type": "image/png"} for image in images]
        return post(self.url, {"model": self.model, "input": parts, "questions": questions}, {"x-goog-api-key": secret("gemini_api_key")})
