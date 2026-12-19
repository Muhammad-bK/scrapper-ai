# T-508 · Kill switches

| | |
| --- | --- |
| Milestone | 5 · Schedule and life cycle |
| Stage | R1 |
| Depends on | T-302, T-502 |
| Requirements | COL-9 |
| Design | SDD 13.5, 10.1 |
| Size | Small |
| Network | No |

## Goal

Give the operator two switches: stop one site, or stop all collection. A running collection stops at its next page.

## Files

- Change: `src/sites.py`, `src/api.py`, `src/api_models.py`, `src/cli.py`, `docs/openapi.json`
- Create: `tests/test_kill_switch.py`

## Build

### `src/sites.py`

```python
def set_site_stopped(site_id: int, stopped: bool) -> None: ...
def set_stop_all(stopped: bool) -> None: ...
def stop_all_is_set() -> bool: ...
```

`set_stop_all` writes `true` or `false` to the `stop_all` row of `service_state`. The fetcher (T-108) and `is_stopped` (T-202) already read both switches.

### Routes

| Route | Body | Does |
| --- | --- | --- |
| `POST /v1/sites/{site_id}/stop` | `{"owner_id": ...}` | `require_watch`, then `set_site_stopped(site_id, True)` |
| `POST /v1/sites/{site_id}/resume` | `{"owner_id": ...}` | `require_watch`, then `set_site_stopped(site_id, False)` |
| `POST /v1/stop-all` | none | `set_stop_all(True)` |
| `POST /v1/resume-all` | none | `set_stop_all(False)` |

Each answers `{"site_id": ..., "stopped": ...}` or `{"stop_all": ...}`. Calling a switch twice is fine and gives the same answer.

In release 1 the user is also the operator, so any holder of the service token may use the two service-wide routes.

### Commands

`stop --site ID`, `resume --site ID`, `stop-all`, `resume-all`. Each prints the new state. These work even when the service is not running.

### What a switch does

- The scheduler queues nothing for a stopped site, and nothing at all while the service-wide stop is on (T-502).
- A collection that starts while stopped is recorded as `skipped` / `kill_switch`, with no request made (T-207).
- A collection that is already running gets a `kill_switch` error at its next request and ends as `partial_coverage` / `kill_switch`, or `total_failure` / `kill_switch` if it had no job yet. Neither counts towards the failure streak (T-503).
- Set-up and repair use the same fetcher, so they stop too.
- Resuming changes only the switch. The scheduler picks the site up on its next tick.

Run `export-openapi` and commit the file.

## Tests

- `stop` on a site sets `stopped`, and `is_stopped` is true. `resume` clears it.
- Owner `u2` gets 404 on `stop` and `resume`.
- `stop-all` and `resume-all` flip `stop_all_is_set`.
- All four routes return 401 without a token.
- With the site stopped, `due_sites` leaves it out. With the service-wide stop on, `due_sites` is empty.
- `collect_site` on a stopped site makes no request and records `skipped` / `kill_switch`.
- **Mid-run.** Wrap the fixture fetcher so that it turns the service-wide stop on after the first list page, and checks `is_stopped` before each request the way the real fetcher does: the run ends as `partial_coverage` / `kill_switch`, `complete` is false, and no vacancy was closed.
- The four commands print the new state.
- After `resume-all`, a `tick` queues the due sites again.

## Done when

- [ ] `uv run pytest tests/test_kill_switch.py tests/test_contract.py` passes
- [ ] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Cancelling a task that is waiting in the queue. It runs, sees the switch, and records a skipped run
