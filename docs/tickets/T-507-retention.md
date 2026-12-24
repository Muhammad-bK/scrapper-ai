# T-507 · Retention

| | |
| --- | --- |
| Milestone | 5 · Schedule and life cycle |
| Stage | R1 |
| Depends on | T-505, T-502 |
| Requirements | VAC-8 |
| Design | SDD 13.4 |
| Size | Medium |
| Network | No |

## Goal

Keep data only as long as agreed: job text for 90 days after a job closed, its key and dates for 12 months.

## Files

- Create: `src/retention.py`, `tests/test_retention.py`
- Change: `src/scheduler.py` (queue the daily task), `src/worker.py` (one handler)

## Build

```python
TEXT_DAYS = 90
ROW_DAYS = 365
TASK_DAYS = 30

def apply_retention(now: datetime | None = None) -> dict: ...
def retention_due(now: datetime) -> bool: ...
```

`apply_retention` runs four statements, each in its own transaction, and returns how many rows each touched.

| # | Rows | Action |
| --- | --- | --- |
| 1 | Vacancies with `status = 'closed'`, `closed_at` older than `TEXT_DAYS`, and `text_removed_at IS NULL` | Set `description`, `location`, `employment_type`, `work_arrangement`, `department`, `pay` and `language` to `NULL`. Set `text_removed_at = now`. Keep the key, title, URLs, company, posting id and all dates |
| 2 | Vacancies with `status = 'closed'` and `closed_at` older than `ROW_DAYS` | Delete |
| 3 | Runs with `started_at` older than `ROW_DAYS` | Delete |
| 4 | Tasks in state `done` or `failed` with `finished_at` older than `TASK_DAYS` | Delete |

Result: `{"text_removed": n, "vacancies_deleted": n, "runs_deleted": n, "tasks_deleted": n}`.

Open vacancies are never touched, however old.

Removing text does **not** take a new `change_seq`. Job Engine already heard that the job closed.

`retention_due(now)` is true when no `retention` task was created on the same UTC day as `now`.

In `src/scheduler.py`, at the end of `tick`: when `retention_due(now)`, `enqueue(TaskKind.RETENTION, None)`.

In `src/worker.py`: `HANDLERS[TaskKind.RETENTION] = lambda task: apply_retention()`.

A vacancy with `text_removed_at` set is never returned by a pull (T-208 already does this), and it no longer counts in coverage because it is closed.

## Tests

With the `db` fixture. Insert vacancies and set `closed_at` by hand. Pass `now`.

- Closed 89 days ago: untouched.
- Closed 91 days ago: the seven text columns are `NULL`, `text_removed_at` is set, and title, key, URL and `first_seen` are kept.
- Running again does not touch that row a second time.
- Closed 366 days ago: the row is gone.
- An open vacancy first seen two years ago: untouched.
- A run 400 days old is deleted. One 100 days old stays.
- A `done` task 31 days old is deleted. A `queued` task of the same age stays.
- The returned counts are right.
- `retention_due` is true before any retention task today, and false after one was queued.
- Two `tick` calls on one day queue exactly one retention task. A `tick` on the next day queues another.
- The worker runs a `retention` task and stores the counts as its result.
- A vacancy whose text was removed is not in any pull, also with cursor 0.

## Done when

- [x] `uv run pytest tests/test_retention.py tests/test_scheduler.py tests/test_worker.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Removing a watch or an owner (T-509, T-510)
- Deleting recipes or recorded pages. They are needed for rollback and replay
