from app.models.decision.base import ChoiceApi, Choice, DecisionProvider, FallbackDecision
from app.models.decision.providers import GeminiDecision, JevDecision, OllamaDecision

DECIDERS = {"ollama": OllamaDecision, "gemini": GeminiDecision, "jev": JevDecision}
