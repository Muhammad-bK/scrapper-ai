# T-302 · API: collections, tasks and runs

| | |
| --- | --- |
| Milestone | 3 · Stage S1 complete |
| Stage | S1 |
| Depends on | T-301, T-207 |
| Requirements | COL-1, COL-3, COL-5, OPS-2 |
| Design | SDD 10.1, 10.3 |
| Size | Small |
| Network | No |

## Goal

Let Job Engine start a collection now, and read what a task and a run did.

## Files

- Change: `src/api.py`, `src/api_models.py`
- Create: `tests/test_api_runs.py`

## Build

### Shapes

```python
class OwnerRequest(BaseModel):           # extra="forbid"
    owner_id: OwnerId

class TaskOut(BaseModel):
    task_id: int
    kind: TaskKind
    state: TaskState
    site_id: int | None
    result: dict[str, Any] | None
    error: str | None
    created_at: datetime
    finished_at: datetime | None

class RunOut(BaseModel):
    run_id: int
    site_id: int
    kind: RunKind
    started_at: datetime
    finished_at: datetime | None
    outcome: Outcome | None
    reason: Reason
    complete: bool
    completeness: Completeness | None
    seen_count: int
    site_count: int | None
    incomplete_count: int
    new_count: int
    changed_count: int
    closed_count: int
    pages: int
    requests: int
    bytes: int
    detail: str | None
```

### Routes

**`POST /v1/sites/{site_id}/collections`**, status 202, returns `{"task_id": int}`:
1. `require_watch(site_id, body.owner_id)`.
2. No active recipe (`get_active_recipe` is `None`): 409, "This site has no approved recipe."
3. `task_id = enqueue(TaskKind.COLLECT, site_id)`. `None`: 409, "A collection is already queued for this site."

**`GET /v1/tasks/{task_id}?owner_id=...`**, returns `TaskOut`:
The task must exist, have a `site_id`, and that site must be watched by the owner. Otherwise 404.

**`GET /v1/runs/{run_id}?owner_id=...`**, returns `RunOut`:
The run must exist and its site must be watched by the owner. Otherwise 404.

`owner_id` in a query string uses the same `OwnerId` pattern. A value that breaks it gives 400.

## Tests

Same set-up as T-301. Make the recipe active with `save_recipe` and `decide_recipe`.

- Starting a collection returns 202 and a `task_id`. The task is `queued` with kind `collect`.
- Starting it again returns 409.
- A site with no active recipe returns 409.
- Owner `u2` gets 404 for the site, for the task and for a run.
- `GET /v1/tasks/{id}` returns `state: queued`. After `complete(task_id, {"run_id": 5})` it returns `state: done` with that result.
- A failed task shows its scrubbed error.
- `GET /v1/runs/{id}` for a run made with `start_run` and `finish_run` returns the outcome, reason and counts.
- Task 9999 and run 9999 return 404.
- `owner_id=bad id!` returns 400.

## Done when

- [ ] `uv run pytest tests/test_api_runs.py` passes
- [ ] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Listing all runs of a site (T-604)
- The scheduler (T-502)
