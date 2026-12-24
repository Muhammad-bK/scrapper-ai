# T-402 · AI gateway

| | |
| --- | --- |
| Milestone | 4 · AI set-up |
| Stage | S2 |
| Depends on | T-002, T-005 |
| Requirements | REL-1, SEC-11, SET-10 |
| Design | SDD 12.7 (last paragraph), 1 (rule 3) |
| Size | Medium |
| Network | No (the tests use a fake provider) |

## Goal

One small module that is the only place an AI provider is called, with the same shape as Job Engine's gateway.

## Files

- Create: `src/llm.py`, `tests/test_llm.py`, `tests/test_import_rules.py`

## Build

```python
class LlmUsage(BaseModel):
    input_tokens: int | None
    output_tokens: int | None

class LlmError(Exception):
    def __init__(self, message: str, sent: bool): ...
    sent: bool     # True when the request may have reached the provider

def generate_structured(prompt: str, schema: type[BaseModel], temperature: float = 0.0, *,
                        model: str | None = None,
                        max_output_tokens: int = 4000) -> tuple[BaseModel, LlmUsage]: ...
```

1. `settings.llm_provider` must be `gemini`. Anything else: `LlmError("unsupported provider", sent=False)`.
2. `settings.gemini_api_key` must be set. Otherwise `LlmError("GEMINI_API_KEY is not set", sent=False)`.
3. `model` defaults to `settings.llm_model`.
4. The call, the same way Job Engine does it. Write the line `from google import genai` **inside** `generate_structured`, not at the top of the file. A service that never makes an AI call then never loads the AI SDK:

```python
from google import genai

client = genai.Client(api_key=settings.gemini_api_key)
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
```

5. Usage: `response.usage_metadata.prompt_token_count` and `candidates_token_count`. Either may be missing; then it is `None`.
6. The answer: `schema.model_validate_json(response.text)`.
7. Errors:
   - An exception from the provider call becomes `LlmError(scrub(str(error)), sent=True)`.
   - An empty answer, or one that does not fit the schema, becomes `LlmError("the answer did not fit the expected shape", sent=True)`. Attach the usage to the error as `error.usage`, because the call was still paid for.
8. Never log the prompt, the answer or the key. Log only the model name and the token counts.
9. The gateway sends exactly the prompt it was given. It adds nothing: no system text, no settings, no environment values.

### `tests/test_import_rules.py`

This test file guards two project rules. It reads the source files as text.

- Only `src/llm.py` may contain `import google` or `from google`.
- Only the files in this allow-list may import `src.llm`: `src/ai_setup.py`, `src/setup_flow.py`, `src/repair.py`. Later tickets may not add to the list without the owner's approval.
- In a fresh interpreter (`subprocess.run`), `import src.llm` leaves `google.genai` out of `sys.modules`.
- In a fresh interpreter, importing each of these modules that exists leaves `src.llm` out of `sys.modules`: `src.collect`, `src.engine`, `src.fetch`, `src.vacancies`, `src.runs`, `src.matching`, `src.scheduler`, `src.retention`. Skip a module that does not exist yet.
- Only `src/fetch.py` may import `httpx`.
- No file in `src/` contains `async def`, `subprocess`, `eval(`, `exec(` or `os.system`.

## Tests

Replace `google.genai.Client` with a fake through `monkeypatch`. No test here may reach the network.

- A good answer returns the parsed object and the token counts.
- The fake receives `response_mime_type`, `response_json_schema`, `temperature` and `max_output_tokens` in `config`, and the model that was asked for.
- With no `model` argument, the fake receives `settings.llm_model`.
- The fake receives exactly the prompt string that was passed.
- A provider exception gives `LlmError` with `sent=True`, and the message holds no key.
- An answer that does not fit the schema gives `LlmError` with `sent=True` and `usage` set.
- A missing key gives `LlmError` with `sent=False`, and the fake was never called.
- `LLM_PROVIDER=other` gives `LlmError` with `sent=False`.
- The import rules above.

One more test, marked `@pytest.mark.paid`: a real call with a ten-word prompt and a one-field schema. It is skipped by default. Only the owner runs it.

## Done when

- [x] `uv run pytest tests/test_llm.py tests/test_import_rules.py` passes
- [x] `uv run pytest` does not run the `paid` test
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Money checks (T-403)
- A second provider. Add one only when the owner asks
- Retries. A failed call is the loop's business (T-411)
