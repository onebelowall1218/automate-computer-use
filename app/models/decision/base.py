from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.models.errors import ModelError


@dataclass
class Choice:
    choice: str
    confidence: float | None = None
    probabilities: dict | None = None
    prompt_tokens: int = 0


class DecisionProvider(ABC):
    """A decision model: picks one option from labelled criteria, given state and screenshots."""
    max_choices = 26

    def __init__(self, model):
        self.model = model

    @abstractmethod
    def choose(self, state, images, instructions, criteria) -> Choice:
        """state: JSON-able dict; images: base64 PNGs; criteria: {choice_id: label}. Returns one of criteria."""

    def __str__(self):
        return f"{type(self).__name__.removesuffix('Decision').lower()}:{self.model}"


class ChoiceApi(DecisionProvider):
    """Template for services that take a 'questions' block and answer {answers: {next_action: {choice, ...}}}."""

    def choose(self, state, images, instructions, criteria):
        questions = {"next_action": {"type": "choice", "instructions": instructions, "criteria": criteria}}
        body = self._send(state, images, questions)
        answer = (body.get("answers") or {}).get("next_action") or {}
        if answer.get("choice") not in criteria:
            raise ModelError(f"{self} chose {answer.get('choice')!r}, which was not offered")
        usage = body.get("usage") or {}
        return Choice(answer["choice"], answer.get("confidence"), answer.get("probabilities"), usage.get("total_input_tokens", 0))

    @abstractmethod
    def _send(self, state, images, questions) -> dict:
        """POST one decision request and return the JSON body."""
