# T-503 · Failure streak

| | |
| --- | --- |
| Milestone | 5 · Schedule and life cycle |
| Stage | R1 |
| Depends on | T-502 |
| Requirements | COL-8, REL-2 |
| Design | SDD 13.3 |
| Size | Small |
| Network | No |

## Goal

After three failed runs in a row, mark the site as needing attention, keep trying once a day, and recover by itself when a run works again.

## Files

- Change: `src/sites.py`, `src/collect.py`
- Create: `tests/test_failure_streak.py`

## Build

```python
def record_site_result(site_id: int, run_id: int, outcome: Outcome, reason: Reason,
                       finished_at: datetime) -> dict: ...
```

In one transaction, with the site row locked:

1. Sort the run into one of three groups:

| Group | Runs | Effect |
| --- | --- | --- |
| Failed | `total_failure` or `authentication_error`, except reason `kill_switch` | `consecutive_failures + 1` |
| Neutral | `skipped`, and any run with reason `kill_switch` | Nothing changes |
| Good | `results`, `successful_empty`, `partial_coverage` | `consecutive_failures = 0` |

2. When `consecutive_failures` is 3 or more and the state is `active`: set the state to `needs_attention`, with `state_reason` "Three collections in a row failed (<reason code>). The site is retried once a day."
3. A good run on a site in `needs_attention`: set the state to `active` and clear `state_reason`.
4. Return the site row.

`finish_run` (T-204) already writes `last_run_id` and `last_success_at`. This function does not touch them. `last_success_at` moves only on `results` and `successful_empty`.

In `src/collect.py`: call `record_site_result(...)` after `finish_run`, and **before** `schedule_next`, so that the 24-hour rule sees the new state.

The daily retry uses no AI. A repair is started only by a user (T-602).

## Tests

With the `db` fixture.

- Two failed runs: `consecutive_failures == 2`, state still `active`.
- A third: state `needs_attention`, and the reason names the reason code.
- After that, `schedule_next` sets `next_run_at` 24 hours ahead.
- A good run on a `needs_attention` site: state `active`, `consecutive_failures == 0`, `state_reason` cleared.
- Fail, fail, good, fail: the streak is 1.
- A `skipped` run does not change the streak. A `total_failure` with reason `kill_switch` does not either.
- `partial_coverage` counts as good: the streak resets.
- `authentication_error` counts as failed.
- A site in `awaiting_approval` or `paused` keeps its state even after three failures.
- End to end with `collect_site`: three runs on a page without its anchor give `needs_attention`. A fourth run on the healthy page gives `active`.

## Done when

- [x] `uv run pytest tests/test_failure_streak.py tests/test_collect.py tests/test_scheduler.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Telling the user. Job Engine reads the site status (T-604)
- Automatic repair. That is release 2
