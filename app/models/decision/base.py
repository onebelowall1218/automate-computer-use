from abc import ABC, abstractmethod
from dataclasses import dataclass
import logging

import requests

from app.models.errors import ModelError

logger = logging.getLogger(__name__)


@dataclass
class Choice:
    choice: str
    confidence: float | None = None
    probabilities: dict | None = None
    prompt_tokens: int = 0
    model: str = ""  # the model that answered
    fallback: bool = False  # answered by a fallback model, not the primary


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
        tokens = usage.get("total_input_tokens") or usage.get("input_tokens", 0)
        return Choice(answer["choice"], answer.get("confidence"), answer.get("probabilities"), tokens, str(self))

    @abstractmethod
    def _send(self, state, images, questions) -> dict:
        """POST one decision request and return the JSON body."""


class FallbackDecision(DecisionProvider):
    """Tries decision models in order: the first is the primary, the rest are fallbacks."""

    def __init__(self, providers):
        self.providers = list(providers)
        super().__init__(self.providers[0].model)
        self.max_choices = self.providers[0].max_choices

    def choose(self, state, images, instructions, criteria):
        errors = []
        for index, provider in enumerate(self.providers):
            if provider.max_choices < len(criteria):
                logger.warning("decision_skipped model=%s options=%s limit=%s", provider, len(criteria), provider.max_choices)
                continue
            try:
                choice = provider.choose(state, images, instructions, criteria)
            except (RuntimeError, requests.RequestException) as error:
                errors.append(f"{provider}: {error}")
                logger.warning("decision_fallback failed=%s error=%s", provider, " ".join(str(error).split())[:300])
                continue
            choice.fallback = index > 0
            if choice.fallback:
                logger.warning("decision_fallback_used model=%s", provider)
            return choice
        raise ModelError("no decision model could answer: " + " | ".join(errors))

    def __str__(self):
        return str(self.providers[0])
