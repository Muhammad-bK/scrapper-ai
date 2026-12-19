# E-07 · Experiment report and working numbers

| | |
| --- | --- |
| Milestone | E · Experiment |
| Stage | S0 |
| Depends on | E-02, E-03, E-04, E-05, E-06, T-116 |
| Requirements | CST-1, DEL-2, COL-6, REL-4 (it confirms or replaces their working numbers) |
| Design | SDD 16 |
| Size | Small |
| Network | No |
| Owner needed | Yes, to decide the numbers |

## Goal

Close the experiment stage: say plainly whether each pass mark was met, and replace the guessed numbers with measured ones.

## Files

- Create: `docs/evidence/S0-report.md`
- Change (only after the owner decided): `src/config.py`, `.env.example`, `docs/SDD.md` (section 16), `docs/SRD.md` (the working numbers), `PROJECT_SPEC.md`, `docs/ASSUMPTIONS.md`

## Build

1. Write `docs/evidence/S0-report.md` with this table, filled from the evidence files:

| Pass mark | Evidence | Met? |
| --- | --- | --- |
| On at least 8 hand-built sites, the AI writes a valid recipe for 6, each for at most 1 USD | `S0-ai-recipe-test.md` | |
| Seven days of replay with no AI keep recall at 95% and field accuracy at 98% | `S0-freshness.md` | |
| No broken run is reported as a healthy empty one | `tests/test_empty_vs_broken.py` | |
| The hostile-page suite passes | `tests/test_hostile.py`, `S0-safety.md` | |

2. Add a second table: each working number, its current value, what was measured, and a proposed value.

| Number | Setting | Now | Measured by |
| --- | --- | --- | --- |
| Size limit | `SCRAPER_SIZE_LIMIT` | 300 | Job counts in the census |
| Default interval | `SCRAPER_DEFAULT_INTERVAL_SECONDS` | 6 hours | Jobs missed at 6, 12 and 24 hours |
| Closing rule | two complete runs | 2 | Flicker counts |
| Cost caps | `AI_CAP_*` | 0.50 / 2 / 10 USD | Cost per site in the AI test |
| AI calls and fetches | `AI_MAX_CALLS`, `AI_MAX_FETCHES` | 8 / 15 | Calls and fetches per site in the AI test |
| Daily request cap | `SCRAPER_DAILY_REQUEST_CAP` | 2,000 | Requests per run in the benchmark |
| Measures M2, M6, M7 | — | 2 hours, 5 jobs, 10 USD | Census and benchmark |

3. Show both tables to the owner. The owner decides each number.
4. Only then change the defaults, in one commit: `src/config.py`, `.env.example`, SDD section 16, the SRD's numbers, and the tests that assert defaults. Every changed number gets a line in the SRD's decision log with the date and the evidence.
5. Update `PROJECT_SPEC.md`: milestone E, its state and evidence.
6. Update `docs/ASSUMPTIONS.md`: remove the assumptions the experiment settled.

Do not change a number the owner has not decided. Do not change a number without evidence.

## Tests

- After step 4, `uv run pytest` passes with the new defaults.

## Done when

- [ ] The report is committed, with every pass mark answered yes or no
- [ ] The owner's decisions are recorded in the report, with the date
- [ ] Code, `.env.example`, SDD and SRD show the same numbers
- [ ] `uv run pytest` passes

## Not in this ticket

- New features
- The memory limit. T-608 measures that
