# T-207 · A collection run

| | |
| --- | --- |
| Milestone | 2 · Collection and vacancies |
| Stage | S1 |
| Depends on | T-108, T-115, T-203, T-205, T-206 |
| Requirements | COL-1, COL-2, DEL-2, REL-1 |
| Design | SDD 8.1, 8.5 |
| Size | Large |
| Network | No |

## Goal

Run one site from start to finish: list pass, the detail pages that are needed, outcome, and vacancy updates.

## Files

- Create: `src/collect.py`, `tests/test_collect.py`

## Build

```python
def collect_site(site_id: int, fetcher: Fetcher | None = None, now: datetime | None = None) -> int: ...
def needs_detail(job_key: str, fingerprint: str, known: dict[str, dict]) -> bool: ...
def qualifies(title: str, total_seen: int, watches: list[dict], size_limit: int) -> bool: ...
```

`collect_site` returns the run id. `now` defaults to the current UTC time.

1. Load the site and its active recipe.
2. If `is_stopped(site_id)`, or there is no active recipe: `start_run`, then `finish_run` with `decide_outcome(stopped=..., has_recipe=..., listing=None, ...)`, and return. Nothing is fetched.
3. `start_run(site_id, recipe_id, RunKind.COLLECT)`.
4. `budget = RunBudget(recipe.limits)`. If `fetcher` is `None`, build `LiveFetcher(site_id, site["allowed_hosts"], budget)`. If a fetcher was passed in and its `budget` attribute is `None`, set `fetcher.budget = budget`, so the run and the fetcher count on the same budget.
5. `listing = list_pass(recipe, fetcher, budget)`.
6. `keys = assign_keys([job.fields for job in listing.jobs])`, and a `list_fingerprint` per job.
7. `known = known_vacancies(site_id)` and `watches = active_watches(site_id)`.
8. If `listing.jobs` is empty, skip to step 11 with no seen jobs.
9. Pick the jobs for the detail pass. A job is picked when `needs_detail(...)` **and** `qualifies(...)` are both true. Order: new keys first, then the rest.
10. For each picked job, in order: stop when `budget.exhausted()`, and count the jobs left as `details_left`. Otherwise run `detail_pass`. A result with no `error_reason` gives `detail_fetched=True, detail_ok=True` and the merged fields. A result with an error gives `detail_fetched=True, detail_ok=False` and the list fields, except `limit_reached`, which gives `detail_fetched=False` and counts in `details_left`.
    A job that was not picked gets `detail_fetched=False, detail_ok=False` and its list fields.
    If the recipe has no `detail` part, every job gets `detail_fetched=True, detail_ok=True` with its list fields, and no request is made.
11. `decision = decide_outcome(stopped=False, has_recipe=True, listing=listing, previous_complete_seen=previous_complete_seen(site_id), details_left=details_left, has_empty_marker=recipe.listing.empty_marker is not None)`.
12. If the decision's outcome is `results`, `partial_coverage` or `successful_empty`: call `apply_run_results(...)` with `before_first_complete_run = not has_complete_run(site_id)` and `company_default = site["name"]`. For any other outcome, change no vacancy.
13. `finish_run` with the decision and the counts. Take `pages`, `requests` and `bytes` from the budget, and `site_count` from the listing. `detail` is the listing's `error_detail`, if any.

`needs_detail`: true when the key is not in `known`; or its stored fingerprint differs; or its stored `detail_state` is `incomplete` or `listed_only`.

`qualifies` (the size rule): true when `total_seen <= size_limit`. Above the limit, true when `title_could_match(watch["criteria"], title)` is true for at least one watch. With no watches at all, false.

No database transaction is open while pages are fetched. Steps 5 and 10 run outside any `connection()` block.

This module must not import `src.llm`, directly or through another module.

## Tests

With the `db` fixture and the fixtures from T-109. Create the site, save and approve the fixture recipe, and add one watch with empty criteria.

`simple_html`, first run:
- The run's outcome is `results`, `complete` is true, `completeness` is `verified`, `seen_count == 5`, `site_count == 5`.
- 4 vacancies are `full` and 1 (job 105) is `incomplete`. `incomplete_count == 1`. `new_count == 5`: every inserted row counts as new, the incomplete one too.
- All 5 rows have `present_at_setup = true`.
- The fetcher was asked for 3 list pages and 5 detail pages.

`simple_html`, second run with the same pages:
- `new_count == 0`. No `change_seq` changed.
- The fetcher was asked for the 3 list pages and only job 105's detail page (it is `incomplete`).

Changes between runs (build a changed page dict in the test):
- A new row 106 on page 1 and a count of 6: one new vacancy, `present_at_setup = false`, and only its detail page plus 105's were fetched.
- Job 102's list location changes: its detail page is fetched again.

Size rule, with `SCRAPER_SIZE_LIMIT=3` set through `monkeypatch`:
- A watch with `role_keywords=["working student"]`: only jobs 101 and 103 get a detail fetch. The other three are `listed_only`.
- A watch with empty criteria: all five are fetched.

Other outcomes:
- `empty_site`: outcome `successful_empty`, complete, no vacancies.
- Page 1 without its anchor: `total_failure` / `structure_changed`, and no vacancy row changes.
- A stopped site: `skipped` / `kill_switch`, and the fetcher was not called.
- A site with no active recipe: `skipped` / `none`.
- `limits.max_requests` set so the budget ends during the detail pass: `partial_coverage` / `limit_reached`, `complete` true, and the unfetched jobs are `listed_only`.
- `simple_json` (no detail part): 3 `full` vacancies, and only list pages were fetched.

Rule check:
- In a fresh interpreter (`subprocess.run`), `import src.collect` leaves `src.llm` and `google.genai` out of `sys.modules`.

## Done when

- [ ] `uv run pytest tests/test_collect.py` passes
- [ ] `uv run ruff check src tests` reports no problems
- [ ] `src/collect.py` is under 250 lines

## Not in this ticket

- The weekly re-read of known jobs (T-506)
- The failure streak (T-503)
- Scheduling (T-502)
- Any AI call. Collection never uses AI
