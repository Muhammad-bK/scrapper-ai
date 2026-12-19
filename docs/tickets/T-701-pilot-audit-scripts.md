# T-701 · Pilot audit scripts

| | |
| --- | --- |
| Milestone | 7 · Pilot |
| Stage | R1 |
| Depends on | T-609 |
| Requirements | Success measures M1 to M7 |
| Design | SRD "Success measures for release 1" |
| Size | Medium |
| Network | No |

## Goal

Make the seven success measures easy to check during the pilot: numbers from the database where possible, and simple sheets for what only a person can judge.

## Files

- Create: `experiments/pilot_audit.py`, `experiments/pilot_templates/` (four CSV templates), `tests/test_pilot_audit.py`

## Build

`uv run python -m experiments.pilot_audit --from YYYY-MM-DD --to YYYY-MM-DD`

Each measure gets one pure function over rows read from the database, and one section in the printed report.

| Measure | From the database | From a person |
| --- | --- | --- |
| M1 Manual checks by users: 0 | — | `m1_user_report.csv`: per user and week, "how many times did you open a watched site by hand, and why" |
| M2 Upkeep: at most 2 hours a month | — | `m2_upkeep_log.csv`: the date, minutes, what was done. The script adds up the minutes |
| M3 False "healthy but empty": 0 | `zero_result_runs(...)`: every run with outcome `successful_empty` in the period, with site, time and whether the recipe used in that run defines an empty marker (read from the recipe's body through `runs.recipe_id`) | `m3_zero_run_audit.csv`: for each such run, "was the site really empty?" |
| M4 Recall 95%, field accuracy 98% | `sample_for_audit(...)`: for each site, the open vacancy count and 10 randomly chosen vacancies (key, title, URL) | `m4_site_audit.csv`: jobs on the live page, jobs missing, fields checked, fields right. The script works out both rates |
| M5 No open job older than 24 hours is missing | `latest_complete_run_age(...)`: per site, hours since the last complete run, and the longest gap between two complete runs in the period | The daily audit line in `m4_site_audit.csv` notes any job that is on the site for more than 24 hours and not collected |
| M6 High-yield jobs no other source delivered: at least 5 a month per user | `delivered_new(...)`: per watch, vacancies first seen in the period that match | Job Engine supplies which of them passed triage and came from no other source. The script only prints the list to compare |
| M7 AI: 0 calls on schedule, at most 10 USD a month | `ai_calls_by_purpose(...)`: calls and cost per `purpose` and month. Any purpose other than `setup` or `repair` is a failure | — |

One more check for M7: every `ai_calls` row belongs to an attempt, and every attempt was started by a user. So the number of AI calls made by the schedule is the number of `ai_calls` rows whose purpose is not `setup` or `repair`. With the current design this is always 0. The check is there to catch a mistake.

The report ends with one line per measure: the number, the target, and `met`, `not met` or `needs a person`.

The script only reads. It writes nothing to the database and makes no request.

## Tests

With the `db` fixture and hand-made rows.

- `zero_result_runs` lists the two empty runs in the period and not the one outside it.
- `sample_for_audit` returns at most 10 vacancies per site, all open, and the same ones for the same random seed.
- `latest_complete_run_age` finds a 30-hour gap.
- `delivered_new` counts only matching, full vacancies first seen in the period.
- `ai_calls_by_purpose` adds up per month, and flags a call with an unknown purpose.
- M2 with a log of 50 and 40 minutes in one month gives 1.5 hours, `met`.
- M4 with 97 of 100 jobs found gives 97% recall, `met`. With 90 it gives `not met`.
- The script on an empty database prints a report with `needs a person` or zero values, and does not fail.

## Done when

- [ ] `uv run pytest tests/test_pilot_audit.py` passes
- [ ] `uv run ruff check .` reports no problems
- [ ] The four templates exist and each has a header line and one example line

## Not in this ticket

- Reading Job Engine's database. M6 needs numbers that Job Engine reports
- Running the pilot (T-702)
