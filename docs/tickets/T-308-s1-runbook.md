# T-308 · Stage S1 runbook and close-out

| | |
| --- | --- |
| Milestone | 3 · Stage S1 complete |
| Stage | S1 |
| Depends on | T-306, T-307 |
| Requirements | OPS-1 (the scraper's side), OPS-2 |
| Design | SDD 19 |
| Size | Small |
| Network | No |

## Goal

Make stage S1 something the owner can run from the README alone, and record that the stage is done.

## Files

- Change: `README.md`, `PROJECT_SPEC.md`, `docs/tickets/README.md`

## Build

1. In `README.md`, replace the section "Run stage S1" with the real commands, tried in order on a fresh clone:
   - install, create the database, apply migrations,
   - `add-site`, `add-watch`, `load-recipe`, `sample`, `approve`, `collect`, `pull`,
   - start the service, call `/health` and `/v1/ping`,
   - `uv run python verify_s1.py`.
   Show the expected output of each step in one line.
2. Add a short section "When the scraper is off": Job Engine must treat a failed call as "no news", keep its cursor, and try again later. State that the scraper keeps no state about what Job Engine received, so nothing is lost.
3. Add a section "Troubleshooting" with the five problems most likely on a first run: database missing, token missing, `SCRAPER_CONTACT` missing, robots.txt disallows, the recipe file has an unknown key. One line each: what you see, what to do.
4. In `PROJECT_SPEC.md`, update the milestone ledger rows for milestones 0 to 3: state and evidence. Evidence is a command and its result, or a file such as `docs/evidence/S1-reference-site.md`.
5. In `docs/tickets/README.md`, mark the finished tickets.
6. Write down, in `PROJECT_SPEC.md` under "Stage S1 pass marks", which marks are met by the scraper alone and which still wait for Job Engine's side:

| Pass mark | Scraper side | Job Engine side |
| --- | --- | --- |
| Reference-site jobs reach Job Engine, and the collected count equals the site's count | T-306 | Its new source adapter |
| Matched plus held-back equals collected. No AI call | T-307 | — |
| Job Engine works fully with the scraper off | "When the scraper is off" | Its own check |

## Tests

- Follow the README on a fresh clone, in a new folder, and confirm every command works as written.

## Done when

- [ ] A fresh clone reaches a green `verify_s1.py` using only the README
- [ ] The ledger shows milestones 0 to 3 with evidence
- [ ] No command in the README needs a cloud account

## Not in this ticket

- Any code change
- Job Engine's own documents
