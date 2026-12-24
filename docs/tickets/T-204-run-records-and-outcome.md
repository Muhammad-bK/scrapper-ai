# T-204 · Run records and outcome

| | |
| --- | --- |
| Milestone | 2 · Collection and vacancies |
| Stage | S1 |
| Depends on | T-202, T-114, T-005 |
| Requirements | COL-3, COL-4, COL-5, OPS-2 |
| Design | SDD 8.2 |
| Size | Medium |
| Network | No |

## Goal

Decide how a run ended, using one fixed table, and keep a record of every run.

## Files

- Create: `src/runs.py`, `tests/test_runs.py`

## Build

```python
class RunDecision(BaseModel):
    outcome: Outcome
    reason: Reason
    complete: bool
    completeness: Completeness | None

class RunCounts(BaseModel):
    seen: int = 0
    site_count: int | None = None
    incomplete: int = 0
    new: int = 0
    changed: int = 0
    closed: int = 0
    pages: int = 0
    requests: int = 0
    bytes: int = 0

def decide_outcome(*, stopped: bool, has_recipe: bool, listing: ListResult | None,
                   previous_complete_seen: int | None, details_left: int) -> RunDecision: ...
def start_run(site_id: int, recipe_id: int | None, kind: RunKind) -> int: ...
def finish_run(run_id: int, decision: RunDecision, counts: RunCounts, detail: str | None = None) -> None: ...
def get_run(run_id: int) -> dict | None: ...
def previous_complete_seen(site_id: int) -> int | None: ...
def has_complete_run(site_id: int) -> bool: ...
```

### `decide_outcome`

A pure function. `seen = len(listing.jobs) + listing.dropped`. The first matching row wins.

| # | Condition | Outcome | Reason | Complete |
| --- | --- | --- | --- | --- |
| 1 | `stopped` | `skipped` | `kill_switch` | no |
| 2 | `not has_recipe` | `skipped` | `none` | no |
| 3 | No jobs, `stopped_by == "error"`, `error_status == 401` | `authentication_error` | `blocked` | no |
| 4 | No jobs, `anchors_ok` is false | `total_failure` | `structure_changed` | no |
| 5 | No jobs, `stopped_by == "error"` | `total_failure` | `listing.error_reason` | no |
| 6 | No jobs, `stopped_by == "limit"` | `total_failure` | `limit_reached` | no |
| 7 | No jobs and `dropped > 0` | `total_failure` | `structure_changed` | no |
| 8 | No jobs, the recipe's empty marker was looked for and `empty_marker_seen` is false | `total_failure` | `structure_changed` | no |
| 9 | No jobs (anchors present, marker present or not defined) | `successful_empty` | `none` | yes |
| 10 | Jobs, and `stopped_by` is `"error"` or `"limit"` | `partial_coverage` | `listing.error_reason`, or `limit_reached` | no |
| 11 | Jobs, `site_count` is known, and `abs(seen - site_count) > max(2, ceil(0.02 * site_count))` | `partial_coverage` | `validation_failed` | no |
| 12 | Jobs, `site_count` is unknown, `previous_complete_seen >= 10`, and `seen * 2 < previous_complete_seen` | `partial_coverage` | `validation_failed` | no |
| 13 | Jobs, and `details_left > 0` | `partial_coverage` | `limit_reached` | yes |
| 14 | Otherwise | `results` | `none` | yes |

For row 8, `decide_outcome` needs to know whether the recipe defines an empty marker. Add a keyword argument `has_empty_marker: bool = False`.

`completeness`: `None` for rows 1 to 8. Otherwise `verified` when `site_count` is known and `seen == site_count`, else `unverified`.

### Records

- `start_run` inserts a row with `started_at = now()` and returns its id.
- `finish_run` writes the decision, the counts, `finished_at = now()` and `detail = scrub(detail)`. It also sets `sites.last_run_id`, and sets `sites.last_success_at = now()` when the outcome is `results` or `successful_empty`.
- `previous_complete_seen` returns `seen_count` of the site's latest finished `collect` run with `complete = true`, or `None`.
- `has_complete_run` is true when such a run exists.

## Tests

`decide_outcome`: one test per row of the table, each building the smallest `ListResult` that reaches that row. Then:
- `seen 100, site_count 100` gives `results` and `verified`.
- `seen 99, site_count 100` gives `results` and `unverified`.
- `seen 97, site_count 100` gives `partial_coverage`.
- `seen 4, site_count 5` gives `results` (the difference of 1 is within 2).
- `seen 4`, no count, `previous_complete_seen 12` gives `partial_coverage`. With `previous_complete_seen 9` gives `results`.
- Row order: a stopped site with no recipe gives row 1.

Records, with the `db` fixture:
- `start_run` then `get_run` shows no outcome yet.
- `finish_run` stores every count, and a `detail` holding `?token=abc` is stored without `abc`.
- After a `results` run, the site's `last_success_at` is set. After a `total_failure` run it is unchanged.
- `previous_complete_seen` ignores sample runs and incomplete runs.

## Done when

- [x] `uv run pytest tests/test_runs.py` passes, with at least 22 tests
- [x] `uv run ruff check src tests` reports no problems
- [x] `decide_outcome` touches no database and no clock

## Not in this ticket

- The failure streak and `needs_attention` (T-503)
- Running a collection (T-207)
