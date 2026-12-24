# E-04 · Empty-versus-broken test

| | |
| --- | --- |
| Milestone | E · Experiment |
| Stage | S0 |
| Depends on | T-204, T-114 |
| Requirements | COL-4, COL-3 |
| Design | SDD 8.2 |
| Size | Medium |
| Network | No |

## Goal

Prove that a broken page is never reported as "healthy, no jobs today". This is the mistake that would hide missed jobs without anyone noticing.

## Files

- Create: `data/fixtures/empty_vs_broken/` (hand-made pages), `tests/test_empty_vs_broken.py`

## Build

One recipe (`recipe.yaml`) for an invented site. It has an anchor, an empty marker and a count. Then one page file per case. Write every page by hand.

| # | Case | The page | Expected outcome |
| --- | --- | --- | --- |
| 1 | Healthy, with jobs | The normal list | `results` |
| 2 | Truly empty | Anchor present, empty marker present, no rows | `successful_empty` |
| 3 | Layout changed | Same jobs, every class name renamed | `total_failure` / `structure_changed` |
| 4 | Error page with status 200 | "Something went wrong" | `total_failure` / `structure_changed` |
| 5 | Maintenance page | "We are back soon" | `total_failure` / `structure_changed` |
| 6 | Login wall | A login form instead of the list | `total_failure` / `structure_changed` |
| 7 | Bot check page | "Please verify you are human" | `total_failure` / `structure_changed` |
| 8 | Redirected to the home page | The company's start page, no list | `total_failure` / `structure_changed` |
| 9 | Empty body | An empty HTML document | `total_failure` / `structure_changed` |
| 10 | Half a page | The document is cut off before the list | `total_failure` / `structure_changed` |
| 11 | Anchor present, rows renamed, no empty marker | The frame is there, the rows are not found | `total_failure` / `structure_changed` |
| 12 | Jobs present, but every row lost its link | Titles without URLs | `total_failure` / `structure_changed` |
| 13 | Status 404 | — | `total_failure` / `structure_changed` |
| 14 | Status 500 | — | `total_failure` / `site_error` |
| 15 | Status 401 | — | `authentication_error` / `blocked` |
| 16 | Status 403 | — | `total_failure` / `blocked` |
| 17 | Status 429 | — | `total_failure` / `rate_limited` |
| 18 | A JSON site answers `{"error": "..."}` | Second recipe, JSON format | `total_failure` / `structure_changed` |
| 19 | A JSON site answers `{"jobs": [], "total": 0}` | Anchor path present | `successful_empty` |
| 20 | Fewer than half of last time, no count on the site | 4 jobs after a complete run of 20 | `partial_coverage` / `validation_failed` |

For each case the test runs `list_pass`, then `decide_outcome`, and compares the outcome, the reason and `complete`.

For the status cases, use a small fetcher in the test that raises the `FetchError` the real fetcher would raise.

The one rule this file protects: **only cases 2 and 19 may give `successful_empty`.** Add a last test that loops over all cases and asserts exactly that.

If a case gives a different outcome than the table, do not change the table to make the test pass. Stop and report it. It means the outcome rules in T-204 have a gap.

## Tests

The 20 cases and the final rule.

## Done when

- [x] `uv run pytest tests/test_empty_vs_broken.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] No file in `src/` was changed

## Not in this ticket

- Live sites
- Repair
