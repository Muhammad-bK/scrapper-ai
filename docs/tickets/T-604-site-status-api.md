# T-604 · API: site status

| | |
| --- | --- |
| Milestone | 6 · Repair, status and deployment |
| Stage | R1 |
| Depends on | T-503, T-513, T-403, T-511 |
| Requirements | OPS-3, REL-2, COL-10 |
| Design | SDD 15 |
| Size | Medium |
| Network | No |

## Goal

Give Job Engine what it needs to show a user the health of each watched site: its state, the last result, the last success and the next run.

## Files

- Create: `src/status.py`, `tests/test_status.py`
- Change: `src/api.py`, `src/api_models.py`, `docs/openapi.json`, `tests/test_isolation.py`

## Build

### `src/status.py`

```python
def is_overdue(site: dict, now: datetime) -> bool: ...
def site_status(site_id: int, owner_id: str, now: datetime | None = None) -> dict | None: ...
def owner_sites(owner_id: str, now: datetime | None = None) -> list[dict]: ...
```

`is_overdue` is pure: the site is `active` or `needs_attention`, is not stopped, and `next_run_at` is more than one `interval_seconds` in the past. This is how a stuck scheduler shows up within one interval (REL-2).

`site_status` returns `None` when the owner has no watch on the site. Otherwise one dict in the shape of `SiteStatusOut`. `owner_sites` returns the same dict for every site the owner watches, ordered by name.

### Shapes

```python
class LastRunSummary(BaseModel):
    run_id: int
    finished_at: datetime | None
    outcome: Outcome | None
    reason: Reason
    completeness: Completeness | None
    seen_count: int
    site_count: int | None
    new_count: int
    changed_count: int
    closed_count: int

class WatchSummary(BaseModel):
    watch_id: int
    status: WatchStatus
    criteria: Criteria
    interval_seconds: int | None
    last_match_at: datetime | None
    suggest_pause: bool

class SiteStatusOut(BaseModel):
    site_id: int
    name: str
    url: str
    state: SiteState
    state_reason: str | None
    stopped: bool
    interval_seconds: int
    next_run_at: datetime | None
    overdue: bool
    last_success_at: datetime | None
    consecutive_failures: int
    last_run: LastRunSummary | None
    active_recipe_version: int | None
    pending_recipe_version: int | None      # a proposed version that waits for a decision
    open_vacancies: int
    ai_spent_month_usd: Decimal
    watch: WatchSummary                     # the caller's own watch only
```

`last_run` is the site's latest finished `collect` run. `ai_spent_month_usd` comes from `month_totals(site_id)`.

The answer shows the caller's own watch. It never shows other watchers, how many there are, or their criteria.

### Routes

- **`GET /v1/sites?owner_id=...`** returns `{"sites": [SiteStatusOut, ...]}`. An owner with no watch gets an empty list, with status 200.
- **`GET /v1/sites/{site_id}?owner_id=...`** returns `SiteStatusOut`, or 404.
- **`GET /v1/sites/{site_id}/runs?owner_id=...&limit=20`** returns `{"runs": [RunOut, ...]}`, newest first. `limit` is 1 to 100.

In `tests/test_isolation.py`: add the two routes that take a site id to `CASES`. Add `GET /v1/sites` to `NOT_OWNER_SCOPED` with the reason "takes no resource id; lists only the caller's sites", and to the leak check of point 4. Add to point 5: Bob's site status for site A shows his own watch only. Run `export-openapi` and commit the file.

## Tests

With the `db` fixture.

- A fresh active site with one good run: state `active`, `last_run.outcome == "results"`, `last_success_at` set, `next_run_at` set, `overdue` false.
- `is_overdue`: `next_run_at` three intervals ago is overdue. Half an interval ago is not. A paused or stopped site is never overdue.
- A site in `needs_attention` shows the state, the reason and `consecutive_failures == 3`.
- A site with a proposed version shows `pending_recipe_version`.
- `open_vacancies` counts only open ones.
- `ai_spent_month_usd` shows this month's settled calls for the site.
- `suggest_pause` is true for a watch that is 61 days old with no match.
- The list route returns only the caller's sites, ordered by name.
- An owner with no watch gets `{"sites": []}`.
- With two owners on one site, each sees only their own watch and criteria.
- The runs route returns runs newest first and honours `limit`. `limit=0` and `limit=101` return 400.
- Owner `u2` gets 404 on the two site routes.

## Done when

- [ ] `uv run pytest tests/test_status.py tests/test_isolation.py tests/test_contract.py` passes
- [ ] `uv run ruff check src tests` reports no problems

## Not in this ticket

- A dashboard. Job Engine shows these values on its own pages
- Counting "new since the last visit". Job Engine does that from its own stored jobs (DEL-8)
