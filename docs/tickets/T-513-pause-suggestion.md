# T-513 · Pause suggestion

| | |
| --- | --- |
| Milestone | 5 · Schedule and life cycle |
| Stage | R1 |
| Depends on | T-303, T-509 |
| Requirements | COL-10 |
| Design | SDD 13.6 |
| Size | Small |
| Network | No |

## Goal

Notice a watch that has brought no matching job for 60 days, and suggest pausing it. Nothing is paused automatically.

## Files

- Change: `src/sites.py`, `src/api.py`
- Create: `tests/test_pause_suggestion.py`

## Build

```python
QUIET_DAYS = 60

def record_match(watch_id: int, when: datetime) -> None: ...
def suggest_pause(watch: dict, now: datetime) -> bool: ...
```

- `record_match` sets `watches.last_match_at = when`.
- In the pull route (`GET /v1/watches/{watch_id}/vacancies`): after `pull(...)` returned, when at least one returned vacancy has the event `new`, call `record_match(watch_id, now)`. The `pull` function itself stays read-only.
- `suggest_pause` is pure. It is true when **all** hold:
  - the watch's status is `active`,
  - the watch was created at least `QUIET_DAYS` ago,
  - `last_match_at` is null, or at least `QUIET_DAYS` ago.

The site status (T-604) shows the value. The user decides.

A repeated pull with an old cursor returns old `new` events again and so refreshes `last_match_at`. That is acceptable: it errs towards not suggesting a pause.

## Tests

- A pull that returns a `new` vacancy sets `last_match_at`.
- A pull that returns nothing, or only `changed` or `closed` events, leaves it alone.
- `suggest_pause`: a watch created 61 days ago with no match: true.
- Created 61 days ago, last match 10 days ago: false.
- Created 61 days ago, last match 61 days ago: true.
- Created 10 days ago, no match: false.
- A paused watch: false.
- The pull answer itself is unchanged, and the contract file needs no update.

## Done when

- [x] `uv run pytest tests/test_pause_suggestion.py tests/test_api_pull.py tests/test_contract.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Showing the suggestion (T-604)
- Pausing anything automatically
