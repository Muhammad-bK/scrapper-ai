# T-412 · Set-up flow

| | |
| --- | --- |
| Milestone | 4 · AI set-up |
| Stage | S2 |
| Depends on | T-405, T-407, T-408, T-411, T-212 |
| Requirements | SET-3, SET-4, SET-9, REG-3, REG-4 |
| Design | SDD 12 (the ladder), 11.2 |
| Size | Large |
| Network | No (the tests use a fake AI and fixtures) |

## Goal

Join the pieces into the set-up ladder: assess, try plain analysis, and use the AI only after the user agreed to a maximum cost.

## Files

- Create: `src/setup_flow.py`, `tests/test_setup_flow.py`, `data/fixtures/needs_ai/` (hand-made)
- Change: `src/worker.py` (two handlers), `src/cli.py` (two commands)

## Build

```python
def run_assessment(site_id: int, fetcher: Fetcher | None = None) -> dict: ...
def start_setup(site_id: int, owner_id: str, max_cost_usd: Decimal, hint: str | None) -> tuple[int, int]: ...
def run_setup(attempt_id: int, fetcher: Fetcher | None = None, generate=None) -> dict: ...
def propose(site_id: int, recipe: Recipe, origin: RecipeOrigin, report: ValidationReport,
            pages: list[tuple[str, str, str]]) -> dict: ...
```

### `propose`

`save_recipe(site_id, recipe, origin)`, then `store_validated(row, report, pages)`. Return the recipe row. `pages` must be the pages that the passing checks read, and nothing else: `store_validated` takes the first `report.list_pages` of them as list pages. Never pass every page the task fetched. The site becomes `awaiting_approval` through `save_recipe`.

### `run_assessment` — the `assess` task

1. `budget = RunBudget(Limits(max_pages=3, max_requests=20, max_megabytes=30, max_seconds=180))`. When no fetcher was given, build `LiveFetcher(site_id, site["allowed_hosts"], budget)`. When one was given and its `budget` is `None`, set `fetcher.budget = budget`.
2. `assessment, page = assess_site(site_id, fetcher)`.
3. Not supported: return `{"supported": False, "reason": assessment.reason}`. `assess_site` already set the state.
4. `found = run_plain_setup(site, assessment, page, fetcher)`.
5. Found: `recipe, report, pages = found`, then `propose(site_id, recipe, RecipeOrigin.PLAIN, report, pages)`. Return `{"supported": True, "recipe_version": n, "method": "plain"}`.
6. Not found: keep the state `registered` and set `state_reason` to "No recipe could be built without AI. AI set-up can be started." Return `{"supported": True, "recipe_version": None, "method": None}`.

### `start_setup`

1. The site must be `registered`. Otherwise `ValueError("set-up cannot start in this state")`. A site that has a live recipe and keeps failing is not set up again. It is repaired (T-602).
2. The site's assessment must exist and be supported. Otherwise `ValueError("the site was not assessed as supported")`.
3. `attempt_id = create_attempt(site_id, AttemptKind.SETUP, max_cost_usd, owner_id, hint)`. It refuses a cost above the cap.
4. `task_id = enqueue(TaskKind.SETUP, site_id, {"attempt_id": attempt_id})`. `None`: mark the attempt `failed` and raise `ValueError("a set-up is already running for this site")`.
5. Set the site to `setting_up`. Return both ids.

### `run_setup` — the `setup` task

1. Load the attempt and the site. `budget = RunBudget(Limits(max_pages=20, max_requests=80, max_megabytes=100, max_seconds=settings.ai_max_seconds))`. Build the fetcher, or hand the budget to the one that was given, as in `run_assessment`. 80 requests cover the worst case: 2 first pages, robots.txt, 15 pages the AI asks for, and 8 submissions that each read up to 7 pages.
2. Fetch the site's URL. If the assessment has a `sample_job_url`, fetch that too. These are `first_pages`. A `FetchError` on the site's URL ends the attempt as `failed` with the reason code in the report.
3. `result = run_ai_loop(attempt_id=..., site=site, fetcher=fetcher, first_pages=..., hint=attempt["hint"], generate=generate or generate_structured)`.
4. Recipe found: `propose(site_id, result.recipe, RecipeOrigin.AI, result.report, result.pages)`. The attempt becomes `succeeded`, with `recipe_id` set.
5. Not found: the attempt becomes `stopped_at_cap`. The site goes back to `registered`, with `state_reason` "AI set-up stopped without a recipe. See the attempt report."
6. In both cases store the report on the attempt: `{"stopped_because": ..., "budget_cap": ..., "steps": [...], "spent_usd": "<attempt_spent>"}`, and set `finished_at`.
7. Return `{"attempt_id": ..., "state": ..., "recipe_version": n or None}`.

An unexpected exception inside `run_setup` must still leave the attempt `failed` and the site out of `setting_up`. Use `try` / `finally` for that, and let the exception go on to the worker.

### Worker and commands

- `HANDLERS[TaskKind.ASSESS] = lambda task: run_assessment(task["site_id"])`.
- `HANDLERS[TaskKind.SETUP] = lambda task: run_setup(task["payload"]["attempt_id"])`.
- Commands: `assess --site ID` runs `run_assessment` now. `setup --site ID --owner OWNER --max-cost USD [--hint TEXT]` calls `start_setup`, then runs `run_setup` now. It prints the attempt's state and what was spent. The `setup` command makes paid AI calls. Its help text says so.

### Fixture `needs_ai`

A hand-made site that plain analysis cannot solve: job rows are `<article class="vac">` with a link to `/p/<number>`, there is no structured data, and a total is shown in `<b id="n">`. Six invented jobs, each with a description of 300 characters or more. Add a `recipe.yaml` that reads it. The fake AI submits this recipe in tests.

## Tests

With the `db` fixture, `FakeAi`, and prices set.

- `run_assessment` on the `structured_site` fixture: a `proposed` recipe with origin `plain`, a stored sample and report, and the site `awaiting_approval`. No `ai_calls` row exists.
- `run_assessment` on `needs_ai`: no recipe, the site stays `registered`, and `state_reason` mentions AI set-up.
- `run_assessment` on a login page: the site is `unsupported`.
- `start_setup` with a cost above the cap raises. So does starting on an `active` site, and on a site with no assessment.
- `start_setup` then `run_setup` with a fake that submits the `needs_ai` recipe: the attempt is `succeeded`, the recipe is `proposed` with origin `ai`, the sample and the report are stored, and the site is `awaiting_approval`. Its recorded pages are the pages of the passing checks only: list pages first, then job pages, no URL twice.
- The attempt's report has `stopped_because: recipe_found`, the steps, and `spent_usd`.
- A fake that always fails: the attempt is `stopped_at_cap`, the report says `max_calls`, and the site is `registered` again.
- A fake that raises `RuntimeError`: the attempt is `failed`, the site is not `setting_up`, and the exception reaches the caller.
- A second `start_setup` while one is open raises.
- A fake that first asks for the site's own URL again, then submits a failing recipe, then the right one: the set-up still succeeds. Pages fetched twice do not break the saving of recorded pages.
- The worker runs an `assess` task and a `setup` task through `HANDLERS`.
- After a successful set-up: approve the recipe, run `collect_site` with the fixture fetcher, and get 6 vacancies. No further `ai_calls` row was written by the collection.

## Done when

- [x] `uv run pytest tests/test_setup_flow.py tests/test_worker.py` passes
- [x] `uv run pytest tests/test_import_rules.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- The API routes (T-413, T-414)
- Repair (T-602)
