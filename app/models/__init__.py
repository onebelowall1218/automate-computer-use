import os

from app.config import load_env
from app.models.decision import DECIDERS, Choice, DecisionProvider, FallbackDecision
from app.models.errors import ModelError
from app.models.llm import LLMS, LlmHandler, LlmProvider, LlmResult, Reply

# Change models in .env (see .env.example) without touching code:
#   PLANNER_MODEL=groq:qwen/qwen3.8-27b       plan mode (an LLM)
#   DECISION_MODEL=gemini:gemini-decision-1   decision mode (a decision model)
#   DECISION_FALLBACK_MODELS=jev:jev-latest,ollama:d3:2b   tried in order when the one before fails (empty = none)
# A spec is "provider:model". A bare name means local Ollama.
# Providers: LLMS in models/llm, DECIDERS in models/decision. To add one, subclass the
# provider, register it in that dict, and use "<name>:<model>". Env vars already set win over .env.
DEFAULT_LLM = "groq:qwen/qwen3.8-27b"
DEFAULT_DECIDER = "gemini:gemini-decision-1"
DEFAULT_FALLBACKS = "jev:jev-latest,ollama:d3:2b"


def _parse(spec, registry):
    """'provider:model' -> (provider class, model). A bare name means local Ollama."""
    name, sep, model = spec.partition(":")
    return (registry[name], model) if sep and name in registry else (registry["ollama"], spec)


def create_llm(spec) -> LlmHandler:
    provider, model = _parse(spec, LLMS)
    return LlmHandler(provider(model))


def create_decider(spec) -> DecisionProvider:
    provider, model = _parse(spec, DECIDERS)
    return provider(model)


def planner_llm():
    load_env()
    return create_llm(os.environ.get("PLANNER_MODEL", DEFAULT_LLM))


def decider():
    load_env()
    primary = create_decider(os.environ.get("DECISION_MODEL", DEFAULT_DECIDER))
    specs = os.environ.get("DECISION_FALLBACK_MODELS", DEFAULT_FALLBACKS)
    fallbacks = [create_decider(spec.strip()) for spec in specs.split(",") if spec.strip()]
    return FallbackDecision([primary, *fallbacks]) if fallbacks else primary
