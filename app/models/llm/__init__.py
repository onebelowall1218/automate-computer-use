from app.models.llm.base import LlmProvider, LlmResult, Reply
from app.models.llm.handler import LlmHandler
from app.models.llm.providers import FallbackLlm, GeminiLlm, GroqLlm, OllamaLlm

LLMS = {"ollama": OllamaLlm, "groq": GroqLlm, "gemini": GeminiLlm}
