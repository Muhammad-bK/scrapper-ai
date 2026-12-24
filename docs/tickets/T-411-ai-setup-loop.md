# T-411 · AI set-up loop

| | |
| --- | --- |
| Milestone | 4 · AI set-up |
| Stage | S2 |
| Depends on | T-402, T-403, T-406, T-409, T-410 |
| Requirements | SET-5, SET-7, SET-9, SET-10, SEC-10, SEC-12 |
| Design | SDD 12.4 |
| Size | Large |
| Network | No (the tests use a fake AI and fixtures) |

## Goal

Let the AI work out a recipe in a few capped steps. The loop is plain Python. The AI only answers questions.

## Files

- Create: `src/ai_setup.py`, `tests/test_ai_setup.py`, `tests/fake_ai.py`

## Build

```python
class LoopResult(BaseModel):
    recipe: Recipe | None
    report: ValidationReport | None
    stopped_because: Literal["recipe_found", "max_calls", "time", "budget"]
    budget_cap: str | None            # which cap refused, when stopped_because == "budget"
    steps: list[dict]                 # one entry per AI call, see below
    pages: list[tuple[str, str, str]] = []   # the pages the passing checks read; empty when no recipe was found

def model_for_call(call_number: int, settings: Settings) -> str: ...
def run_ai_loop(*, attempt_id: int, site: dict, fetcher: Fetcher,
                first_pages: list[FetchResult],
                hint: str | None = None,
                old_recipe: dict | None = None, failure: str | None = None,
                generate=generate_structured, validate=validate_recipe,
                clock=time.monotonic) -> LoopResult: ...
```

`model_for_call`: calls 1 to 5 use `settings.llm_model`. Calls 6 and later use `settings.llm_model_strong` when it is set, otherwise `settings.llm_model`.

`run_ai_loop`:

1. `views` starts with one `(url, build_page_view(...))` per page in `first_pages`. `last_report = None`. `fetches = 0`. `call_number = 0`.
2. Repeat:
   1. `call_number >= settings.ai_max_calls`: stop with `max_calls`.
   2. More than `settings.ai_max_seconds` have passed since the start: stop with `time`.
   3. `call_number += 1`. Build the prompt with `build_prompt(site_url=site["url"], allowed_hosts=site["allowed_hosts"], page_views=views, last_report=last_report, hint=hint, old_recipe=old_recipe, failure=failure)`.
   4. `call_id = reserve(attempt_id, model, len(prompt), settings.ai_max_output_tokens, purpose="repair" if old_recipe is not None else "setup")`. `BudgetRefused`: stop with `budget` and the cap's name.
   5. `step, usage = generate(prompt, AiStep, model=model, max_output_tokens=settings.ai_max_output_tokens)`.
      - Success: `settle(call_id, usage.input_tokens, usage.output_tokens)`.
      - `LlmError` with `sent == False`: `mark_failed(call_id, False)`. With `sent == True`: when the error carries `usage`, `settle` with it; otherwise `mark_failed(call_id, None)`. Set `last_report = "Your last answer could not be read. Answer with one JSON object in the required shape."` and continue with the next round.
   6. `result = check_step(step, site["allowed_hosts"], fetches, settings.ai_max_fetches)`. Not allowed: `last_report = "That was not allowed, because: " + result.reason`, and continue.
   7. `fetch_page`: `fetches += 1`, and add 1 to `ai_attempts.fetches`. Fetch with `fetcher.get(step.url)`. On success add the view. On `FetchError`: `last_report = "That page could not be fetched (<reason code>)."`. Continue.
   8. `submit_recipe`: `recording = RecordingFetcher(fetcher)` (from T-210), then `report = validate(step.recipe, site, recording)`. Passed: stop with `recipe_found`, and put `recording.pages` into the result's `pages`. A new `RecordingFetcher` for each submission keeps the pages of a failed try out of the result. Failed: `last_report = "The recipe failed these checks:\n" + failed_checks_text(report)`. Continue.
3. Return the `LoopResult`.

**Steps.** Each AI call adds one dict: `n`, `model`, `action` (or `unreadable`), `url_shown` (the fetched URL without its query string, when there is one), `outcome` (`fetched`, `fetch_failed`, `refused`, `checks_failed`, `checks_passed`, `unreadable`) and `cost_usd` as a string. Every string in a step goes through `scrub`. A step never holds the prompt, the answer text, or the AI's `notes`.

Rules:

- The loop never reads owner ids, criteria or settings other than the `ai_*` and `llm_*` ones. It passes only the listed values to `build_prompt`.
- A refusal by the policy code uses up one AI call. That is intended.
- No database transaction is open during an AI call or a page fetch.

### `tests/fake_ai.py`

```python
class FakeAi:
    """Answers from a script. Records every prompt it was given."""
    def __init__(self, answers: list[AiStep | Exception]): ...
    prompts: list[str]
    models: list[str]
    def __call__(self, prompt, schema, temperature=0.0, *, model=None, max_output_tokens=4000): ...
```

It returns `(answer, LlmUsage(input_tokens=1000, output_tokens=200))`, or raises the scripted exception. When the script runs out, it repeats the last answer.

## Tests

With the `db` fixture, prices set, an attempt made with `create_attempt`, and `fixture_fetcher("simple_html")`.

- **One call.** The fake submits the fixture recipe at once: `recipe_found`, 1 step, `checks_passed`, and one settled `ai_calls` row with purpose `setup`. `pages` holds 7 pages (2 list, 5 job pages) and no URL twice.
- **Purpose.** With `old_recipe` given, the `ai_calls` row has purpose `repair`.
- **Fetch, then submit.** The fake asks for `/job/101`, then submits: 2 steps, `fetched` then `checks_passed`. The second prompt contains a view of that page. `ai_attempts.fetches` is 1.
- **Revise.** The fake submits a recipe with a wrong anchor, then the right recipe: 2 steps, and the second prompt contains "failed these checks" and the word `anchors`. `pages` holds only the pages of the second, passing try.
- **Policy refusal.** The fake asks for `http://169.254.169.254/`: the step is `refused`, the fetcher was not called for it, and the next prompt contains "not allowed".
- **Fetch cap.** With `AI_MAX_FETCHES=1`, a second fetch request is `refused`.
- **Call cap.** A fake that always submits a failing recipe stops with `max_calls` after exactly `ai_max_calls` calls.
- **Model switch.** With `LLM_MODEL_STRONG` set and priced, calls 6 to 8 use it. Without it, all calls use `LLM_MODEL`.
- **Time cap.** With a fake clock that jumps past `ai_max_seconds` after the first call: `time`.
- **Money cap.** With `max_cost_usd` that fits one call only: the second round stops with `budget` and `budget_cap == "attempt"`.
- **No price.** With no price set: stops with `budget`, `budget_cap == "no_price"`, and the fake was never called.
- **Unreadable answer.** The fake raises `LlmError(..., sent=True)` once, then submits: 2 steps, the first is `unreadable`, and its call is `uncertain`.
- **Not sent.** `LlmError(..., sent=False)`: the call row is `failed` and costs nothing.
- **Fetch failure.** The fake asks for a page that is not recorded: `fetch_failed`, and the loop goes on.
- **Privacy.** In every prompt the fake received: no owner id, no token, no criteria text. Put marker strings into a watch's criteria and into the environment first.
- **Steps are clean.** No step holds the prompt or the AI's notes, and `url_shown` has no query string.

## Done when

- [x] `uv run pytest tests/test_ai_setup.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] `src/ai_setup.py` is under 250 lines

## Not in this ticket

- Starting an attempt, saving the recipe, changing the site's state (T-412)
- Real AI calls (E-06, T-417)
