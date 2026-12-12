import logging
from time import perf_counter

from pydantic import ValidationError

from app.models.errors import ModelError
from app.models.llm.base import LlmResult

logger = logging.getLogger(__name__)


class LlmHandler:
    """Asks a provider for JSON matching a pydantic model, with one repair retry."""

    def __init__(self, provider):
        self.provider = provider

    @property
    def model(self):
        return str(self.provider)

    def ask_json(self, schema, system, user, images=()) -> LlmResult:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        started, tokens = perf_counter(), [0, 0]
        reply = self._complete(messages, schema, images, tokens)
        try:
            return LlmResult(schema.model_validate_json(reply), perf_counter() - started, *tokens, model=self.model)
        except (ValidationError, ValueError) as error:
            logger.warning("llm_invalid_output model=%s error=%s", self.model, " ".join(str(error).split())[:300])
            messages += [{"role": "assistant", "content": reply},
                         {"role": "user", "content": f"That JSON was invalid: {error}. Reply with corrected JSON only."}]
        try:
            value = schema.model_validate_json(self._complete(messages, schema, images, tokens))
        except (ValidationError, ValueError) as error:
            raise ModelError(f"model returned invalid JSON twice: {error}") from error
        return LlmResult(value, perf_counter() - started, *tokens, repaired=True, model=self.model)

    def _complete(self, messages, schema, images, tokens):
        reply = self.provider.complete(messages, schema, images)
        tokens[0] += reply.prompt_tokens
        tokens[1] += reply.output_tokens
        return reply.text
