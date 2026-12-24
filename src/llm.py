"""The AI gateway: the only module that calls an AI provider (SDD 1, SDD 12.7).

The provider's SDK is imported inside `generate_structured`, so a service that never makes an AI call
never loads it. Only set-up and repair code may import this module.
"""

from pydantic import BaseModel, ValidationError

from src.config import get_settings
from src.logsafe import get_logger, scrub

_log = get_logger("llm")


class LlmUsage(BaseModel):
    input_tokens: int | None
    output_tokens: int | None


class LlmError(Exception):
    """A failed AI call. `sent` is True when the request may have reached the provider."""

    def __init__(self, message: str, sent: bool) -> None:
        super().__init__(message)
        self.sent = sent
        self.usage: LlmUsage | None = None


def generate_structured(
    prompt: str,
    schema: type[BaseModel],
    temperature: float = 0.0,
    *,
    model: str | None = None,
    max_output_tokens: int = 4000,
) -> tuple[BaseModel, LlmUsage]:
    """Send the prompt as it is and return the answer parsed into `schema`, with the token counts."""
    settings = get_settings()
    if settings.llm_provider != "gemini":
        raise LlmError("unsupported provider", sent=False)
    api_key = settings.gemini_api_key
    if not api_key:
        raise LlmError("GEMINI_API_KEY is not set", sent=False)
    model = model or settings.llm_model

    from google import genai

    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config={
                "response_mime_type": "application/json",
                "response_json_schema": schema.model_json_schema(),
                "temperature": temperature,
                "max_output_tokens": max_output_tokens,
            },
        )
    except Exception as error:  # Named in T-402: any provider failure becomes an LlmError.
        # The original error is not chained: its text could hold the key.
        raise LlmError(scrub(str(error).replace(api_key, "[removed]")), sent=True) from None

    metadata = getattr(response, "usage_metadata", None)
    usage = LlmUsage(
        input_tokens=getattr(metadata, "prompt_token_count", None),
        output_tokens=getattr(metadata, "candidates_token_count", None),
    )
    _log.info(
        "AI call model=%s input_tokens=%s output_tokens=%s", model, usage.input_tokens, usage.output_tokens
    )

    text = getattr(response, "text", None)
    try:
        if not text:
            raise ValueError("empty answer")
        answer = schema.model_validate_json(text)
    except (ValidationError, ValueError):
        error = LlmError("the answer did not fit the expected shape", sent=True)
        error.usage = usage
        raise error from None
    return answer, usage
