# T-609 · Replay command and stage R1 check script

| | |
| --- | --- |
| Milestone | 6 · Repair, status and deployment |
| Stage | R1 |
| Depends on | T-501, T-601, T-603, T-604, T-605, T-606, T-607, T-506, T-507, T-512 |
| Requirements | RCP-7, REL-1, and a re-check of every R1 requirement |
| Design | SDD 18 |
| Size | Large |
| Network | No |

## Goal

Two things: a command that replays every live recipe against its recorded pages, and one script that proves the whole pilot feature set without the network.

## Files

- Create: `src/replay.py`, `tests/test_replay.py`, `verify_r1.py`, `tests/test_verify_r1.py`
- Change: `src/cli.py` (one command), `.github/workflows/checks.yml` (run the three verify scripts)

## Build

### Replay (RCP-7)

```python
def replay_recipe(recipe_row: dict) -> dict: ...
def replay_all() -> list[dict]: ...
```

`replay_recipe`:
1. Build `replay_fetcher(recipe_row["id"])` from T-210.
2. Count the recipe's recorded pages with the role `list`. Run `list_pass` with `max_pages` set to that number, so the replay reads exactly the list pages that were recorded. Then run `detail_pass` for each job whose detail page is recorded.
3. Compare with the jobs in the stored sample, position by position, for as many jobs as the sample holds: the same URL and the same title. Fewer jobs read than the sample holds is a difference.
4. Return `{"site_id": ..., "version": ..., "ok": bool, "jobs": n, "differences": [...]}`. A difference is a short plain sentence with a field name and a position, never page text.

A recipe with no recorded pages returns `ok: False` with the difference "no recorded pages".

`replay_all` runs it for every `active` recipe.

Command: `replay [--site ID]`. It prints one line per recipe and returns 1 when any is not ok. Run it after every change to `src/engine.py`, `src/extract.py`, `src/structured.py`, `src/textclean.py` or `src/jsonpath.py`. `AGENTS.md` says so.

### `verify_r1.py`

Same style as the other two scripts: a throwaway database, fixture fetchers, `FakeAi`, explicit times instead of waiting, one `PASS` or `FAIL` line per check.

| # | Check |
| --- | --- |
| 1 | A due site is queued by one scheduler tick and collected by the worker |
| 2 | The interval follows the shortest wish of the active watches, inside 1 hour to 7 days |
| 3 | A passing error is retried and the run still succeeds |
| 4 | `Retry-After` longer than 120 seconds ends the request at once |
| 5 | Three failed runs give `needs_attention`, with a retry one day later |
| 6 | One good run gives `active` again |
| 7 | A changed title is delivered as `changed` with `changed_fields` |
| 8 | A changed description alone is not delivered again |
| 9 | A job missing from two complete runs is delivered as `closed` |
| 10 | A job missing from incomplete runs stays open |
| 11 | A returning job is delivered as `reopened` |
| 12 | A full job is read again after 7 days, and not before |
| 13 | Text is removed 90 days after closing, and the row after 12 months |
| 14 | The site switch and the service switch stop collection, and a run in progress stops at its next page |
| 15 | Pausing the last watch pauses the site. Resuming brings it back |
| 16 | Removing a watch deletes its criteria |
| 17 | Removing an owner leaves that owner's id nowhere in the database |
| 18 | Another owner gets "not found" on every owner-scoped route |
| 19 | Two tasks run at most at once, and never two for one site |
| 20 | Rollback makes the earlier version live again |
| 21 | A repair keeps the old recipe live until approval, and keeps vacancy keys |
| 22 | A repair that changes the keys is refused by the continuity check |
| 23 | The site status shows state, last outcome, last success, next run and overdue |
| 24 | Held-back titles add up with the coverage count |
| 25 | The cost call shows per-site and monthly spending |
| 26 | The full health call reports a stale scheduler as degraded |
| 27 | Replay of every live recipe is ok |
| 28 | No collection, scheduler or retention code imports the AI gateway |
| 29 | Stages S1 and S2 still pass (run both scripts) |

### CI

Add a step to `.github/workflows/checks.yml` that runs `verify_s1.py`, `verify_s2.py` and `verify_r1.py` after the unit tests.

## Tests

- `replay_recipe` on a recipe sampled from `simple_html` is ok, with 5 jobs (the sample read two list pages).
- After changing the stored sample's first title by hand, it reports one difference that names `title` and position 1, and holds no page text.
- A recipe with no recorded pages is not ok.
- The command returns 0 when all are ok and 1 otherwise.
- `tests/test_verify_r1.py` runs the script and expects exit code 0 and 29 `PASS` lines.

## Done when

- [ ] `uv run python verify_r1.py` prints 29 `PASS` lines and exits with 0
- [ ] `uv run pytest` passes
- [ ] `uv run ruff check .` reports no problems
- [ ] No database named `job_scraper_test_*` is left behind

## Not in this ticket

- Live sites. The pilot covers those (T-702)
