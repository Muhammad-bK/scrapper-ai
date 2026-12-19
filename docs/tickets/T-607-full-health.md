# T-607 · Full health call

| | |
| --- | --- |
| Milestone | 6 · Repair, status and deployment |
| Stage | R1 |
| Depends on | T-502, T-511, T-604 |
| Requirements | OPS-5, REL-2 |
| Design | SDD 15 |
| Size | Small |
| Network | No |

## Goal

One call that tells Job Engine and the operator whether the scraper is really working: the database, the scheduler and the queue.

## Files

- Change: `src/status.py`, `src/api.py`, `src/api_models.py`, `docs/openapi.json`, `tests/test_isolation.py`
- Create: `tests/test_health_full.py`

## Build

```python
HEARTBEAT_MAX_AGE_SECONDS = 120
QUEUE_MAX_WAIT_SECONDS = 3600

def full_health(now: datetime | None = None) -> dict: ...
```

```python
class HealthOut(BaseModel):
    status: Literal["ok", "degraded", "down"]
    problems: list[str]                  # plain sentences, empty when ok
    database: bool
    migrations: int                      # rows in schema_migrations
    worker_enabled: bool                 # SCRAPER_RUN_WORKER
    heartbeat_age_seconds: int | None    # None when no heartbeat was ever written
    queued_tasks: int
    running_tasks: int
    oldest_queued_seconds: int | None
    stop_all: bool
    sites_needing_attention: int
    sites_overdue: int
    version: str
```

Rules for `status`:

| Status | When |
| --- | --- |
| `down` | The database cannot be reached. Every other field then has its empty value, and the call still answers 200 |
| `degraded` | The worker is enabled and the heartbeat is missing or older than `HEARTBEAT_MAX_AGE_SECONDS`; or the oldest queued task has waited longer than `QUEUE_MAX_WAIT_SECONDS`; or at least one site is overdue |
| `ok` | Otherwise |

- `stop_all` being on is **not** a problem by itself. It is the operator's choice. It is shown.
- With `stop_all` on, overdue sites and a waiting queue do not count as problems.
- `problems` has one plain sentence per reason, for example "The scheduler has not reported for 5 minutes."
- `sites_overdue` uses `is_overdue` from T-604.

### Route

**`GET /v1/health/full`** needs the token and returns `HealthOut`. It takes no owner id and shows only totals, never a site's name.

`GET /health` stays as it is: open, with no database access.

In `tests/test_isolation.py`, add the route to `NOT_OWNER_SCOPED` with the reason "totals only". Run `export-openapi` and commit the file.

## Tests

With the `db` fixture. Pass `now`.

- A fresh database with a heartbeat 10 seconds old: `ok`, no problems.
- A heartbeat 300 seconds old with the worker enabled: `degraded`, with a sentence about the scheduler.
- No heartbeat at all with the worker enabled: `degraded`. With `SCRAPER_RUN_WORKER=false`: `ok`.
- A queued task that has waited two hours: `degraded`. The same with `stop_all` on: `ok`, and `stop_all` is true.
- An overdue site: `degraded`, `sites_overdue == 1`.
- A site in `needs_attention` is counted, and does not by itself change the status.
- `queued_tasks` and `running_tasks` count correctly.
- `migrations` equals the number of migration files.
- With `connection` patched to raise: `status == "down"`, `database` is false, and the route still answers 200.
- 401 without a token.
- The answer contains no site name and no owner id.

## Done when

- [ ] `uv run pytest tests/test_health_full.py tests/test_isolation.py tests/test_contract.py` passes
- [ ] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Alerts and emails. Release 1 shows status inside Job Engine only
- Metrics endpoints or any monitoring service
