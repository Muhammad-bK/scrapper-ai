# T-212 · Worker

| | |
| --- | --- |
| Milestone | 2 · Collection and vacancies |
| Stage | S1 |
| Depends on | T-209, T-207, T-211, T-007 |
| Requirements | COL-1 |
| Design | SDD 11.2 |
| Size | Medium |
| Network | No |

## Goal

Run queued tasks in the background, one at a time for now, inside the service or on its own.

## Files

- Create: `src/worker.py`, `tests/test_worker.py`
- Change: `src/api.py` (start and stop the worker in `lifespan`)

## Build

```python
def run_task(task: dict) -> dict: ...
def work_once() -> bool: ...
def run_forever(stop: threading.Event, idle_seconds: float = 1.0) -> None: ...
def start_in_background() -> tuple[list[threading.Thread], threading.Event]: ...
def main() -> None: ...
```

`run_task` maps a task to its function and returns a small result dict:

| Kind | Call | Result |
| --- | --- | --- |
| `sample` | `sample_recipe(task["site_id"], task["payload"]["version"])` | `{"version": ..., "jobs": <number of sampled jobs>}` |
| `collect` | `collect_site(task["site_id"])` | `{"run_id": ...}` |
| anything else | raise `ValueError("unknown task kind: <kind>")` | — |

Keep the mapping in one dict named `HANDLERS`, from kind to a function `handler(task: dict) -> dict` that makes the call in the table and returns the result dict. `run_task` looks the kind up and calls it. Later tickets add entries to it.

`work_once`:
1. `requeue_expired()`.
2. `task = claim()`. If `None`, return `False`.
3. Call `run_task(task)` inside `try`. On success, `complete(task["id"], result)`. On any `Exception`, log it with the scrubbed message and call `fail(task["id"], str(error))`.
4. Return `True`.

This `try` is one of the few places where a broad `except Exception` is allowed: one failing task must not stop the worker. The error must always be stored and logged.

`run_forever` calls `work_once()` in a loop until `stop` is set. When `work_once()` returns `False`, it waits `idle_seconds` with `stop.wait(...)`.

`start_in_background` starts `run_forever` in one daemon thread named `scraper-worker-1`. It returns a list with that thread, and the stop event. It is a list because later tickets add a scheduler thread (T-502) and a second worker (T-512) to it.

`main` (`uv run python -m src.worker`) calls `migrate()`, then `run_forever` until Ctrl-C.

In `src/api.py`, `lifespan`: after `migrate()`, when `get_settings().scraper_run_worker` is true, call `start_in_background()`. On shutdown, set the stop event and join every thread in the list, for at most 10 seconds in total.

## Tests

With the `db` fixture. Replace the real handlers with fakes through `monkeypatch.setitem(worker.HANDLERS, ...)`.

- `work_once()` on an empty queue returns `False`.
- With one queued `collect` task and a fake handler that returns `{"run_id": 7}`: `work_once()` returns `True`, the task is `done`, and its result is `{"run_id": 7}`.
- A handler that raises `RuntimeError("boom token=abc")`: the task is `failed`, the stored error contains `boom` and not `abc`, and `work_once()` still returns `True`.
- A task with an unknown kind is `failed` with a message naming the kind. Insert it with SQL.
- `run_forever` with a stop event set from another thread after 0.2 seconds returns.
- `start_in_background()` processes a queued task within 3 seconds. Then set the stop event and join.
- One end-to-end test with real handlers: `simple_html` site, recipe saved, a `sample` task queued. Patch `src.sample.LiveFetcher` so it returns the fixture fetcher. After `work_once()`, the recipe has a sample.

API:
- With `SCRAPER_RUN_WORKER=false`, starting the app with `TestClient` starts no thread whose name starts with `scraper-`.
- With `true`, a thread whose name starts with `scraper-worker` exists while the client is open, and none is left after it closes.

## Done when

- [x] `uv run pytest tests/test_worker.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] `uv run python -m src.worker` starts and stops cleanly with Ctrl-C

## Not in this ticket

- A second worker thread and the per-site lock (T-512)
- The scheduler (T-502)
- Handlers for `assess`, `setup`, `repair` and `retention` (T-412, T-602, T-507)
