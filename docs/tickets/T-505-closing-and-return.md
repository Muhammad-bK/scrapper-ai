# T-505 · Closing and return

| | |
| --- | --- |
| Milestone | 5 · Schedule and life cycle |
| Stage | R1 |
| Depends on | T-504, T-207 |
| Requirements | VAC-7, VAC-2 |
| Design | SDD 13.2 |
| Size | Medium |
| Network | No |

## Goal

Mark a job as closed when two complete collections in a row no longer show it, and flag it when it comes back.

## Files

- Change: `src/vacancies.py`, `src/collect.py`
- Create: `tests/test_closing.py`

## Build

`apply_run_results` gets one more argument: `complete: bool`. `collect_site` passes `decision.complete`.

Constant: `MISSED_RUNS_TO_CLOSE = 2`.

Inside the same transaction, after the seen jobs are applied:

**When `complete` is true:**
1. Every `open` vacancy of the site that was **not** seen in this run gets `missed_runs + 1`.
2. One that reaches `MISSED_RUNS_TO_CLOSE` becomes `closed`: `closed_at = now`, `last_event = 'closed'`, `changed_fields = '{}'`, a new `change_seq`. Add 1 to `counts.closed`.

**When `complete` is false:** no vacancy is counted as missing. Nothing closes.

**Return, in every run:** a `closed` vacancy that is seen again becomes `open`: `closed_at = NULL`, `missed_runs = 0`, `last_event = 'reopened'`, a new `change_seq`.

A seen vacancy always gets `missed_runs = 0` (T-206 does that already).

Only the vacancies that were seen and the missing open ones are touched. Use one `UPDATE` for the missing ones, not a loop over all rows.

A run with outcome `successful_empty` is complete. Two of those in a row close every open vacancy of the site. That is right: the site really shows no jobs, and its anchor or empty marker proved the page is healthy.

## Tests

With the `db` fixture. Call `apply_run_results` directly, and once through `collect_site`.

- A vacancy missing from one complete run: still `open`, `missed_runs == 1`.
- Missing from a second complete run: `closed`, `closed_at` set, a new `change_seq`, `counts.closed == 1`.
- A pull after the old cursor returns it with event `closed`.
- Missing once, seen again: `missed_runs == 0`, still `open`, no event.
- Missing from three **incomplete** runs: still `open`, `missed_runs == 0`.
- Complete, incomplete, complete, with the vacancy missing each time: closed after the second complete run.
- A closed vacancy seen again: `open`, `last_event == 'reopened'`, a new `change_seq`, and a pull returns it with event `reopened`.
- A vacancy that was never `full` closes too, and no pull returns it.
- Two `successful_empty` runs close all open vacancies of the site.
- Vacancies of another site are not touched.
- Coverage counts no longer include the closed vacancy.
- Through `collect_site`: remove job 102 from the fixture pages, run twice, and job 102 is closed while the other four stay open.
- A failed run (`total_failure`) changes no vacancy.

## Done when

- [ ] `uv run pytest tests/test_closing.py tests/test_vacancies_apply.py tests/test_collect.py` passes
- [ ] `uv run python verify_s1.py` still passes
- [ ] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Removing old text (T-507)
- Changing the number 2. E-07 decides it from the benchmark
