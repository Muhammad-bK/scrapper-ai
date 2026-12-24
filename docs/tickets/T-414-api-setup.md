# T-414 · API: start set-up and read an attempt

| | |
| --- | --- |
| Milestone | 4 · AI set-up |
| Stage | S2 |
| Depends on | T-413 |
| Requirements | SET-3, SET-8, SET-9, SET-10 |
| Design | SDD 12.4, 10.1 |
| Size | Small |
| Network | No |

## Goal

Let a user allow paid AI work on a site up to a stated maximum, and see afterwards what was tried and what it cost.

## Files

- Change: `src/api.py`, `src/api_models.py`, `docs/openapi.json`
- Create: `tests/test_api_setup.py`

## Build

### Shapes

```python
class StartSetupRequest(BaseModel):            # extra="forbid"
    owner_id: OwnerId
    max_cost_usd: Decimal = Field(gt=0, decimal_places=4)
    hint: str | None = Field(default=None, max_length=500)

class StartSetupOut(BaseModel):
    attempt_id: int
    task_id: int
    max_cost_usd: Decimal
    cap_usd: Decimal               # the service's cap per attempt, for display

class AttemptOut(BaseModel):
    attempt_id: int
    site_id: int
    kind: AttemptKind
    state: AttemptState
    max_cost_usd: Decimal
    spent_usd: Decimal
    calls: int
    fetches: int
    recipe_version: int | None
    report: dict[str, Any] | None
    started_at: datetime
    finished_at: datetime | None

class SetupOfferOut(BaseModel):
    site_id: int
    can_start: bool
    reason: str | None
    cap_usd: Decimal
    site_month_left_usd: Decimal
    total_month_left_usd: Decimal
```

### Routes

**`GET /v1/sites/{site_id}/setup?owner_id=...`**, returns `SetupOfferOut`.
This is what Job Engine shows before it asks for permission (SET-3). `cap_usd` is `settings.ai_cap_attempt_usd`. The two "left" values are the monthly caps minus `month_totals`, never below zero. `can_start` is false, with a plain reason, when the site's state does not allow set-up, the site is not assessed as supported, a price is not set, or either "left" value is zero.

**`POST /v1/sites/{site_id}/setup`**, status 202, returns `StartSetupOut`.
1. `require_watch`.
2. `max_cost_usd` above `settings.ai_cap_attempt_usd`: 400, "The maximum cost is above the limit per attempt."
3. `start_setup(...)`. A `ValueError` gives 409 with its message.

**`GET /v1/sites/{site_id}/attempts/{attempt_id}?owner_id=...`**, returns `AttemptOut`.
`require_watch`. The attempt must belong to the site, otherwise 404. `spent_usd` is `attempt_spent`. The answer never contains the hint or `requested_by`.

There is no way to start set-up without a `max_cost_usd`. That value is the user's permission.

Run `export-openapi` and commit the file.

## Tests

With the `db` fixture, a registered and assessed site (`needs_ai`), prices set.

- The offer shows `can_start: true` and the cap.
- With no price set, the offer shows `can_start: false` and a reason about prices.
- Starting with `max_cost_usd: "0.25"` returns 202, an attempt in state `running`, and a `setup` task. The site is `setting_up`.
- A body without `max_cost_usd` returns 400.
- `max_cost_usd: "5.00"` returns 400. `"0"` and `"-1"` return 400.
- Starting twice returns 409.
- Starting on an `active` site returns 409.
- Owner `u2` gets 404 on all three routes.
- After `run_setup` with a `FakeAi`: `GET` the attempt shows `succeeded`, `calls`, `spent_usd`, `recipe_version`, and a report with steps.
- The attempt answer does not contain the hint text or the owner id.
- An attempt id of another site returns 404.

## Done when

- [x] `uv run pytest tests/test_api_setup.py tests/test_contract.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Repair (T-603)
- The cost overview (T-606)
