from app.models.decision.base import ChoiceApi, Choice, DecisionProvider
from app.models.decision.providers import GeminiDecision, OllamaDecision

DECIDERS = {"ollama": OllamaDecision, "gemini": GeminiDecision}
