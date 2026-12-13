from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class Reply:
    text: str
    prompt_tokens: int = 0
    output_tokens: int = 0
    model: str = ""  # the model that answered, when it was not the primary


@dataclass
class LlmResult:
    value: object
    seconds: float
    prompt_tokens: int = 0
    output_tokens: int = 0
    repaired: bool = False
    model: str = ""


class LlmProvider(ABC):
    """Transport to one LLM backend: chat messages in, JSON text out."""

    reasoning_effort = None  # "none" asks a reasoning model to answer straight away (short, clean JSON); not every provider uses it

    def __init__(self, model):
        self.model = model

    @abstractmethod
    def complete(self, messages, schema, images=()) -> Reply:
        """messages: [{"role", "content"}] with the system message first; images: base64 PNGs for the first user turn."""

    def __str__(self):
        return f"{type(self).__name__.removesuffix('Llm').lower()}:{self.model}"
