# T-502 · Scheduler

| | |
| --- | --- |
| Milestone | 5 · Schedule and life cycle |
| Stage | R1 |
| Depends on | T-212, T-207 |
| Requirements | COL-6, REL-1 |
| Design | SDD 11.3 |
| Size | Medium |
| Network | No |

## Goal

Collect every active site on its interval, without anyone starting it.

## Files

- Create: `src/scheduler.py`, `tests/test_scheduler.py`
- Change: `src/worker.py` (start the scheduler thread), `src/collect.py` (set the next run time)

## Build

```python
def site_interval(site_id: int) -> int: ...
def schedule_next(site_id: int, finished_at: datetime) -> datetime: ...
def due_sites(now: datetime) -> list[int]: ...
def write_heartbeat(now: datetime) -> None: ...
def tick(now: datetime | None = None) -> int: ...
def run_scheduler(stop: threading.Event, every_seconds: float = 30.0) -> None: ...
```

- `site_interval`: the smallest `interval_seconds` among the site's **active** watches that set one. If none set one, `settings.scraper_default_interval_seconds`. Keep the result between 3,600 and 604,800.
- `schedule_next`: write `sites.interval_seconds = site_interval(site_id)` and `sites.next_run_at = finished_at + interval`. For a site in state `needs_attention`, `next_run_at = finished_at + 24 hours`. Return the new time.
- `due_sites`: ids of sites where all of these hold:
  - state is `active` or `needs_attention`,
  - `stopped` is false, and the service-wide stop is off,
  - at least one watch is `active`,
  - an active recipe exists,
  - `next_run_at` is null or `<= now`,
  - no `collect` task is queued or running for it.
  Order by `next_run_at`, nulls first.
- `write_heartbeat`: upsert the key `worker_heartbeat` in `service_state`, with the time as an ISO string.
- `tick`: `write_heartbeat(now)`, then `enqueue(TaskKind.COLLECT, site_id)` for each due site. Return how many were queued.
- `run_scheduler`: call `tick()` until `stop` is set, waiting `every_seconds` between calls with `stop.wait`. An exception inside `tick` is logged and the loop goes on.

In `src/collect.py`: at the end of every `collect_site`, also for skipped and failed runs, call `schedule_next(site_id, now)`.

In `src/worker.py`: `start_in_background` also starts one thread named `scraper-scheduler` that runs `run_scheduler` with the same stop event, and adds it to the list of threads it returns. `src/api.py` already joins every thread in that list, so it needs no change.

The scheduler only adds tasks. It never fetches and never imports `src.llm`.

## Tests

With the `db` fixture. Pass `now` explicitly.

- `site_interval`: no watch interval gives the default. Watches with 7,200 and 86,400 give 7,200. A paused watch's interval is ignored.
- `schedule_next` on an `active` site with interval 7,200 sets `next_run_at` two hours later. On a `needs_attention` site it sets 24 hours.
- A site that is active, has a watch and a recipe, and `next_run_at` in the past is due.
- Not due: `next_run_at` in the future; state `paused`, `registered`, `awaiting_approval`, `unsupported` or `retired`; `stopped`; the service-wide stop on; no active watch; no active recipe; an open collect task.
- `tick` queues one collect task per due site, and a second `tick` right after queues none.
- `tick` writes the heartbeat.
- After `collect_site` with a fixture fetcher, `next_run_at` is `now + interval`.
- After a skipped run, `next_run_at` is still moved forward.
- `run_scheduler` with a stop event set after 0.2 seconds returns. A `tick` that raises once does not end the loop.
- With the worker started through the API's `lifespan`, a thread named `scraper-scheduler` exists.
- End to end: a due site, one `tick`, one `work_once` with a patched fetcher: a run exists and `next_run_at` moved.

## Done when

- [x] `uv run pytest tests/test_scheduler.py tests/test_worker.py tests/test_collect.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] No scheduling library was added

## Not in this ticket

- The failure streak and the daily retry rule's state change (T-503)
- The daily retention task (T-507)
- Changing a watch's interval through the API (T-509)
