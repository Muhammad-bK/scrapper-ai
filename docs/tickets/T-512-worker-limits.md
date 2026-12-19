# T-512 · Worker limits

| | |
| --- | --- |
| Milestone | 5 · Schedule and life cycle |
| Stage | R1 |
| Depends on | T-212, T-502 |
| Requirements | REL-3 |
| Design | SDD 11.2 |
| Size | Medium |
| Network | No |

## Goal

Run at most two tasks at once, and never two for the same site, even when a second copy of the service or an operator command is running.

## Files

- Change: `src/worker.py`, `src/cli.py`
- Create: `tests/test_worker_limits.py`

## Build

### Worker threads

`start_in_background` starts `settings.scraper_workers` threads (default 2), named `scraper-worker-1`, `scraper-worker-2`, and the one scheduler thread. All share one stop event, and all are in the list it returns. The value must be between 1 and 4. Anything else raises `ValueError` at start.

### One site at a time

```python
SITE_LOCK_CLASS = 724300

@contextmanager
def site_lock(site_id: int) -> Iterator[bool]: ...
```

`site_lock` opens its own database connection and calls `SELECT pg_try_advisory_lock(%s, %s)` with `SITE_LOCK_CLASS` and the site id. It yields whether the lock was taken. On exit it unlocks, when it held the lock, and closes the connection. The lock belongs to that connection, so the connection must stay open for the whole task.

In `work_once`, after a task was claimed and when it has a `site_id`:

1. Enter `site_lock(task["site_id"])`.
2. Lock taken: run the task as before.
3. Lock not taken: `release(task["id"], 60)`. The task goes back to the queue for 60 seconds, and its attempt is not counted. Log one line. Return `True`.

A task with no `site_id` (retention) needs no lock.

### Operator commands

The `collect`, `sample`, `assess` and `setup` commands run in their own process. Wrap each in the same `site_lock`. When the lock is not free, print `error: this site is busy, try again in a minute` and return 1.

### Why both checks

The task table already allows only one running task per site (T-209). The lock also covers what the table cannot see: an operator command, and a task of another kind that a second service started.

## Tests

With the `db` fixture.

- With `SCRAPER_WORKERS=2`, two worker threads and one scheduler thread exist. With `1`, one worker. With `0` or `9`, start raises.
- `site_lock(5)` yields true. A second `site_lock(5)` from another thread, while the first is held, yields false. After the first exits, it yields true again.
- `site_lock(5)` and `site_lock(6)` can be held together.
- A claimed task whose site lock is held elsewhere goes back to `queued`, cannot be claimed now, and its `attempts` did not go up.
- **Two at most.** Queue collect tasks for four sites. Use a fake handler that counts how many run at the same moment and waits 0.3 seconds. With 2 workers, the highest count is 2.
- **One per site.** Queue a `collect` and a `sample` task for one site, with the same slow fake handler: they never overlap.
- The `collect` command returns 1 with the "busy" message while the site's lock is held.
- A handler that raises still releases the lock.
- All T-212 tests still pass.

## Done when

- [ ] `uv run pytest tests/test_worker_limits.py tests/test_worker.py` passes
- [ ] `uv run ruff check src tests` reports no problems
- [ ] After the tests, `SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'` is 0 in the test database

## Not in this ticket

- More than one service process. One process is the plan. The lock only makes a second one harmless
- A limit per host. One site is one host list
