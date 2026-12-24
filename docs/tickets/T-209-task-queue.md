# T-209 · Task queue

| | |
| --- | --- |
| Milestone | 2 · Collection and vacancies |
| Stage | S1 |
| Depends on | T-004, T-005, T-006 |
| Requirements | COL-1 (work is started on demand and survives a restart) |
| Design | SDD 11.1 |
| Size | Medium |
| Network | No |

## Goal

Keep background work in a database table, so it survives a restart and never runs twice at once for one site.

## Files

- Create: `src/tasks.py`, `tests/test_tasks.py`

## Build

```python
def enqueue(kind: TaskKind, site_id: int | None, payload: dict | None = None,
            run_after: datetime | None = None) -> int | None: ...
def claim(lease_seconds: int = 1800) -> dict | None: ...
def complete(task_id: int, result: dict | None = None) -> None: ...
def fail(task_id: int, error: str) -> None: ...
def release(task_id: int, delay_seconds: int) -> None: ...
def requeue_expired(max_attempts: int = 3) -> int: ...
def get_task(task_id: int) -> dict | None: ...
```

- `enqueue` inserts a `queued` row and returns its id. If the unique index `tasks_one_open_per_site_kind` refuses it, return `None`. Catch only `psycopg.errors.UniqueViolation`.
- `claim` runs one statement:

```sql
UPDATE tasks
   SET state = 'running',
       lease_until = now() + make_interval(secs => %s),
       attempts = attempts + 1
 WHERE id = (
        SELECT t.id FROM tasks t
         WHERE t.state = 'queued' AND t.run_after <= now()
           AND NOT EXISTS (SELECT 1 FROM tasks r
                            WHERE r.site_id = t.site_id AND r.state = 'running')
         ORDER BY t.run_after, t.id
         FOR UPDATE SKIP LOCKED
         LIMIT 1)
RETURNING *;
```

  It returns the row as a dict, or `None`.
- `complete` sets `state = 'done'`, `result`, `finished_at = now()`, `lease_until = NULL`.
- `fail` sets `state = 'failed'`, `error = scrub(error)`, `finished_at = now()`, `lease_until = NULL`.
- `release` puts a running task back: `state = 'queued'`, `run_after = now() + delay`, `lease_until = NULL`, and `attempts = attempts - 1`.
- `requeue_expired` finds `running` tasks with `lease_until < now()`. One with `attempts < max_attempts` goes back to `queued`. Any other becomes `failed` with error `lease expired`. It returns how many rows it touched.

## Tests

With the `db` fixture and one or two sites:

- `enqueue` returns an id, and `get_task` shows `queued`.
- A second `enqueue` of the same kind for the same site returns `None`.
- A different kind for the same site works. The same kind for another site works.
- `claim` returns the oldest due task and marks it `running` with `attempts == 1`.
- A task with `run_after` in the future is not claimed.
- While one task of a site is `running`, another task of that site is not claimed, but a task of another site is.
- `claim` on an empty queue returns `None`.
- `complete` stores the result. After it, a new task of the same kind for that site can be queued.
- `fail` stores a scrubbed error: a message holding `token=abc` is stored without `abc`.
- `release(task_id, 60)` makes the task `queued` again, not claimable now, and leaves `attempts` where it was before the claim.
- A running task whose `lease_until` is set to the past is requeued by `requeue_expired`. After three such rounds it is `failed`.
- Two connections calling `claim` at the same moment get two different tasks. Use two threads and a `threading.Barrier`.

## Done when

- [x] `uv run pytest tests/test_tasks.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] No broker, queue library or scheduler package was added

## Not in this ticket

- Running tasks (T-212)
- Scheduling collections (T-502)
