# T-307 · Stage S1 check script

| | |
| --- | --- |
| Milestone | 3 · Stage S1 complete |
| Stage | S1 |
| Depends on | T-303, T-304, T-305, T-116 |
| Requirements | RCP-1, RCP-2, REL-1, DEL-4, VAC-3, COL-4, SEC-6 |
| Design | SDD 18 |
| Size | Medium |
| Network | No |

## Goal

One command that proves stage S1 works end to end, without the network and without AI.

## Files

- Create: `verify_s1.py` (at the top of the repository), `tests/test_verify_s1.py`

## Build

`uv run python verify_s1.py` prints one line per check, `PASS <name>` or `FAIL <name>: <why>`, then a summary line. The exit code is 0 only when every check passed.

The script creates its own throwaway database on `TEST_DATABASE_URL`, named `job_scraper_test_<random>`, and drops it at the end, also after a failure. It refuses to run against any database whose name does not start with `job_scraper_test_`. It sets `DATABASE_URL` to that database for its own process only.

Use fixture fetchers everywhere. Nothing in this script may open a network connection.

| # | Check | How |
| --- | --- | --- |
| 1 | Migrations apply to an empty database | `migrate()` |
| 2 | A site, a watch and a recipe can be created | `simple_html`, owner `demo`, empty criteria |
| 3 | A sample finds jobs and writes no vacancy | `sample_recipe` with the fixture fetcher |
| 4 | Approval makes the recipe active | `decide_recipe` |
| 5 | A collection gives `results`, verified | `seen_count == site_count == 5` |
| 6 | A job with a short description is held back | 4 full, 1 incomplete |
| 7 | Counts add up | `matched + held_back == collected` for an empty watch and for a `working student` watch |
| 8 | A second run reports nothing new | `new_count == 0`, and a pull after the first cursor is empty |
| 9 | A repeated pull is safe | Two pulls with cursor 0 return the same keys |
| 10 | An empty site is healthy | `empty_site` gives `successful_empty` |
| 11 | A broken page is not healthy | The same site without its anchor gives `total_failure` / `structure_changed`, and no vacancy changes |
| 12 | The engine is shared | `simple_json`, with a different recipe, runs through the same `collect_site` and gives 3 vacancies |
| 13 | A recipe cannot carry code | A recipe dict with an unknown key is refused by `recipe_errors` |
| 14 | Collection never loads AI code | In a fresh interpreter, importing `src.collect` leaves `src.llm` out of `sys.modules`, and importing `src.collect`, `src.worker` and `src.api` leaves `google.genai` out |
| 15 | Another owner sees nothing | A pull with a different owner id returns nothing |
| 16 | The contract file matches the code | Same comparison as T-305 |

Keep each check a small function that returns `None` or raises `AssertionError` with a plain message.

## Tests

- `tests/test_verify_s1.py` runs the script with `subprocess.run` and expects exit code 0 and 16 `PASS` lines.

## Done when

- [x] `uv run python verify_s1.py` prints 16 `PASS` lines and exits with 0
- [x] After the run, no database named `job_scraper_test_*` is left behind
- [x] `uv run pytest tests/test_verify_s1.py` passes
- [x] `uv run ruff check .` reports no problems

## Not in this ticket

- Live sites (T-306)
- Job Engine's side of the hand-over
