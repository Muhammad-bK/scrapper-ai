# T-606 · API: AI cost

| | |
| --- | --- |
| Milestone | 6 · Repair, status and deployment |
| Stage | R1 |
| Depends on | T-403, T-511 |
| Requirements | OPS-4, SET-10, CST-1 |
| Design | SDD 15 |
| Size | Small |
| Network | No |

## Goal

Show what AI set-up and repair cost: per site, and for the month.

## Files

- Change: `src/budget.py`, `src/api.py`, `src/api_models.py`, `docs/openapi.json`, `tests/test_isolation.py`
- Create: `tests/test_api_costs.py`

## Build

### `src/budget.py`

```python
def cost_overview(owner_id: str, month: str | None = None) -> dict: ...
```

`month` is `YYYY-MM` in UTC. The default is the current month. A badly shaped value raises `ValueError`.

It returns:

```python
{
    "month": "2026-12",
    "service_spent_usd": Decimal,        # all sites together
    "service_cap_usd": Decimal,          # AI_CAP_TOTAL_MONTH_USD
    "site_cap_usd": Decimal,             # AI_CAP_SITE_MONTH_USD
    "attempt_cap_usd": Decimal,          # AI_CAP_ATTEMPT_USD
    "sites": [
        {"site_id": 3, "name": "...", "spent_usd": Decimal, "calls": 4, "attempts": 1},
    ],
}
```

- "Spent" follows the counting rule of T-403: settled calls at their cost, reserved and uncertain calls at their reserved amount, failed calls at zero.
- `sites` lists only sites the owner watches, also those with zero spending this month, ordered by name.
- `service_spent_usd` is one number for all sites. It names nobody.

### Route

**`GET /v1/costs?owner_id=...&month=YYYY-MM`** returns that shape as `CostOut`. A bad `month` gives 400.

Money values are sent as strings with four decimals, the way Pydantic writes `Decimal`.

In `tests/test_isolation.py`, add `GET /v1/costs` to `NOT_OWNER_SCOPED` with the reason "takes no resource id; lists only the caller's sites", and add it to the leak check of point 4: Bob never sees a site that only Alice watches.

Run `export-openapi` and commit the file.

## Tests

With the `db` fixture. Two sites; `u1` watches both, `u2` watches one. Insert `ai_calls` rows by hand with known costs.

- `u1` sees both sites with the right sums, calls and attempts.
- `u2` sees one site. The other site's id and name are nowhere in the answer.
- `service_spent_usd` is the same for both owners and equals the sum of all counted calls.
- A settled call counts at `cost_usd`, a reserved one at `reserved_usd`, a failed one at zero.
- Calls from last month are left out by default, and shown with `month=<last month>`.
- `month=2026-13` and `month=december` return 400.
- A site with no AI call shows `spent_usd` of zero.
- The three caps equal the settings.
- No `float` appears in the answer: every money value parses as a `Decimal` string.

## Done when

- [ ] `uv run pytest tests/test_api_costs.py tests/test_isolation.py tests/test_contract.py` passes
- [ ] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Changing a cap through the API. Caps are settings
- Cost of anything other than AI calls
