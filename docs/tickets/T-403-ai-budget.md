# T-403 · AI budget

| | |
| --- | --- |
| Milestone | 4 · AI set-up |
| Stage | S2 |
| Depends on | T-401, T-002 |
| Requirements | SEC-12, CST-1, SET-10 |
| Design | SDD 12.7 |
| Size | Medium |
| Network | No |

## Goal

Make sure no AI call can start unless its worst-case cost fits under all three caps, and record what every call cost.

## Files

- Create: `src/budget.py`, `tests/test_budget.py`

## Build

```python
class BudgetRefused(Exception):
    cap: Literal["no_price", "attempt", "site_month", "total_month"]

def price_for(model: str) -> tuple[Decimal, Decimal] | None: ...
def estimate_usd(model: str, prompt_chars: int, max_output_tokens: int) -> Decimal: ...
def create_attempt(site_id: int, kind: AttemptKind, max_cost_usd: Decimal,
                   requested_by: str, hint: str | None) -> int: ...
def reserve(attempt_id: int, model: str, prompt_chars: int, max_output_tokens: int,
            purpose: str = "setup") -> int: ...
def settle(call_id: int, input_tokens: int | None, output_tokens: int | None) -> None: ...
def mark_failed(call_id: int, charged: bool | None) -> None: ...
def attempt_spent(attempt_id: int) -> Decimal: ...
def month_totals(site_id: int | None = None) -> dict: ...
```

**Prices.** `price_for` returns the input and output price per million tokens. `settings.llm_model` uses `llm_price_input_usd_per_mtok` and `llm_price_output_usd_per_mtok`. `settings.llm_model_strong` uses the two `llm_strong_price_*` settings. Any other model, or a price that is not set, gives `None`.

**Estimate.** Input tokens are `ceil(prompt_chars / 3)`. Output tokens are `max_output_tokens`. Cost is `input * price_in / 1_000_000 + output * price_out / 1_000_000`, rounded **up** to four decimals. Use `Decimal` only, never `float`.

**`create_attempt`** refuses a `max_cost_usd` that is zero, negative, or above `settings.ai_cap_attempt_usd`, with `ValueError`. It cuts `hint` at 500 characters.

**`reserve`**, in one transaction:
1. `SELECT pg_advisory_xact_lock(724200)`.
2. `price_for(model)` is `None`: raise `BudgetRefused("no_price")`.
3. Work out the estimate.
4. Add up what already counts, using this rule for each `ai_calls` row:

| Status | Counts as |
| --- | --- |
| `reserved`, `uncertain` | `reserved_usd` |
| `settled` | `cost_usd` |
| `failed` | 0 |

5. Refuse, in this order, when the sum plus the estimate is larger than the cap:

| Sum over | Cap | Refusal |
| --- | --- | --- |
| This attempt's calls | The attempt's `max_cost_usd` | `attempt` |
| This site's calls since the first day of this month (UTC) | `settings.ai_cap_site_month_usd` | `site_month` |
| All calls since the first day of this month (UTC) | `settings.ai_cap_total_month_usd` | `total_month` |

6. Insert the `ai_calls` row with status `reserved`, the provider, the model, `purpose` and `reserved_usd`. Add 1 to `ai_attempts.calls`. Return the call id.

**`settle`** works out the real cost from the token counts, rounded up to four decimals, and sets status `settled`. If either count is `None`, the cost is the reserved amount.

**`mark_failed`**: `charged is False` sets status `failed`. `True` or `None` sets `uncertain`, which keeps counting at the reserved amount.

**`attempt_spent`** returns what counts for one attempt, by the table in step 4.

**`month_totals`** returns `{"month": "YYYY-MM", "spent_usd": Decimal, "calls": int}` for one site, or for all sites when `site_id` is `None`.

## Tests

With the `db` fixture. Set prices through `monkeypatch`: input 1.00 and output 2.00 per million tokens for `LLM_MODEL`.

- `estimate_usd(model, 3000, 4000)` is `Decimal("0.0090")`.
- An estimate is rounded up: 1 character and 1 output token gives `Decimal("0.0001")`.
- A model with no price: `reserve` raises `BudgetRefused` with `cap == "no_price"`, and no row is written.
- `create_attempt` with a cost above the attempt cap raises `ValueError`.
- A reservation that fits returns an id. The row is `reserved` and the attempt's `calls` is 1.
- With `max_cost_usd = 0.0100`: the first reservation of 0.0090 works, the second is refused with `attempt`.
- After `settle` with small token counts, the attempt has room again.
- `mark_failed(id, False)` frees the amount. `mark_failed(id, None)` does not.
- Site cap: with `AI_CAP_SITE_MONTH_USD=0.0100`, a second attempt on the same site is refused with `site_month`. An attempt on another site works.
- Total cap: with `AI_CAP_TOTAL_MONTH_USD=0.0100`, the other site is refused with `total_month`.
- A call dated last month (set `created_at` by hand) does not count against this month.
- `settle` with `None` tokens stores the reserved amount as the cost.
- `month_totals()` adds up settled and uncertain calls, and reports the month as `YYYY-MM`.
- Two threads reserving at the same moment, with room for only one: exactly one succeeds.

## Done when

- [x] `uv run pytest tests/test_budget.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] `src/budget.py` contains no `float(`

## Not in this ticket

- Calling the AI (T-402, T-411)
- The cost API (T-606)
