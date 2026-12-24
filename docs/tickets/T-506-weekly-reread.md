# T-506 · Weekly re-read

| | |
| --- | --- |
| Milestone | 5 · Schedule and life cycle |
| Stage | R1 |
| Depends on | T-504 |
| Requirements | COL-7 |
| Design | SDD 8.5 |
| Size | Small |
| Network | No |

## Goal

Read each known job's page again once a week. A list page often does not show that a closing date or the pay changed.

## Files

- Change: `src/collect.py`
- Create: `tests/test_reread.py`

## Build

Two constants in `src/collect.py`:

```python
REREAD_AFTER_DAYS = 7
REREAD_PER_RUN = 50
```

Change how `collect_site` picks jobs for the detail pass:

1. As before: jobs that are new, whose list fingerprint changed, or whose `detail_state` is `incomplete` or `listed_only`, when they qualify under the size rule.
2. **New:** jobs that are `full`, were seen in this run, and whose `detail_fetched_at` is older than `REREAD_AFTER_DAYS`. Take at most `REREAD_PER_RUN` of them, oldest `detail_fetched_at` first.
3. Order of work: group 1 first, then group 2. When the run budget ends, the rest of group 2 simply waits for the next run. That does **not** make the run `partial_coverage`: `details_left` counts only jobs of group 1.

A re-read that works updates the fields and `detail_fetched_at`. Watched fields that differ are flagged by T-504.

A re-read that fails (the detail page gives an error) must not make a `full` vacancy `incomplete`. Keep the stored fields and the stored state, and leave `detail_fetched_at` as it was, so it is tried again next run.

`known_vacancies` already returns `detail_fetched_at`. `collect_site` already takes `now`.

## Tests

With the `db` fixture and `simple_html`.

- Run once at time T. Run again at T + 1 day: only job 105's detail page is fetched (it is `incomplete`).
- Run again at T + 8 days: the detail pages of the four `full` jobs are fetched again, and their `detail_fetched_at` is the new time.
- Run again at T + 9 days: none of those four is fetched.
- With `REREAD_PER_RUN` patched to 2: two are re-read in one run, the other two in the next.
- A re-read finds a new `closes_at`: the vacancy is flagged `changed` with `['closes_at']`.
- A re-read whose page answers 404: the vacancy stays `full` with its old text, and `detail_fetched_at` is unchanged.
- A budget that ends during group 2: the outcome is still `results`, not `partial_coverage`.
- A re-read never happens for a vacancy that was not seen in this run.

## Done when

- [x] `uv run pytest tests/test_reread.py tests/test_collect.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- New settings. The two numbers are constants until the pilot shows a need
