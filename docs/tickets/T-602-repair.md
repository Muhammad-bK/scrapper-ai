# T-602 · Repair

| | |
| --- | --- |
| Milestone | 6 · Repair, status and deployment |
| Stage | R1 |
| Depends on | T-412, T-503 |
| Requirements | REP-1, REP-2, REP-3 |
| Design | SDD 14 |
| Size | Large |
| Network | No (the tests use a fake AI and fixtures) |

## Goal

When a site changed and its recipe stopped working, let the user start a new investigation. The AI gets the old recipe and what went wrong. The old recipe stays live until the user approves the new one.

## Files

- Create: `src/repair.py`, `tests/test_repair.py`, `data/fixtures/changed_site/` (hand-made)
- Change: `src/worker.py` (one handler), `src/cli.py` (one command)

## Build

```python
def failure_evidence(site_id: int) -> str: ...
def continuity_check(jobs: list[dict[str, str]], known: dict[str, dict]) -> Check: ...
def start_repair(site_id: int, owner_id: str, max_cost_usd: Decimal, hint: str | None) -> tuple[int, int]: ...
def run_repair(attempt_id: int, fetcher: Fetcher | None = None, generate=None) -> dict: ...
```

### `failure_evidence`

One short text built from the site's latest `collect` run: its outcome, its reason code, and its scrubbed `detail`. At most 500 characters. No page content.

### `continuity_check`

The new recipe must still read the jobs the site already has, under the same keys. Otherwise every job would arrive again as "new".

- `jobs` are the jobs the checks read (up to two list pages). Give each a key with `assign_keys`.
- `known` is `known_vacancies(site_id)`.
- **Skipped** (recorded as passed, detail `skipped: too few jobs to compare`) when fewer than 5 vacancies are known as open, or fewer than 5 jobs were read.
- **Passes** when at least half of the jobs that were read have a key that is in `known`.
- The check's name is `continuity`.

### `start_repair`

1. The site must have an active recipe, and its state must be `active` or `needs_attention`. Otherwise `ValueError("repair needs a site with a live recipe")`.
2. `create_attempt(site_id, AttemptKind.REPAIR, max_cost_usd, owner_id, hint)`.
3. `enqueue(TaskKind.REPAIR, site_id, {"attempt_id": attempt_id})`. `None`: mark the attempt `failed` and raise `ValueError("a repair is already running for this site")`.
4. **Do not change the site's state.** Collection goes on with the old recipe.

### `run_repair`

1. Load the attempt, the site and the active recipe. Build the run budget and the fetcher exactly as `run_setup` does.
2. Fetch the site's URL: that is the page as it is now. A `FetchError` here ends the attempt as `failed`.
3. **Free step first.** `assess_page` on that page, then `run_plain_setup(site, assessment, page, fetcher)`. If it finds a recipe, run `continuity_check` on its report's sample. If that passes too, use this recipe and skip the AI.
4. **AI step.** `run_ai_loop(..., old_recipe=<active recipe body>, failure=failure_evidence(site_id), hint=attempt["hint"], validate=checked)`. `checked` is a small function that calls `validate_recipe`, appends the `continuity` check to the report, and sets `passed` to false when that check failed. This way the AI hears about a continuity failure and can revise, inside the same caps.
5. Recipe found: `propose(site_id, recipe, origin, report, pages)` from T-412. `pages` come from `run_plain_setup` or from the loop result, so they are the pages of the passing checks. Origin is `plain` or `ai`. The attempt becomes `succeeded`.
6. Not found: the attempt becomes `stopped_at_cap`. The site and its active recipe stay exactly as they were.
7. Store the report on the attempt, as `run_setup` does.

`save_recipe` leaves the site's state alone here, because the site is `active` or `needs_attention`. So the old recipe keeps collecting until the user approves the new sample. On approval, `decide_recipe` makes the new one `active`, the old one `superseded`, and the site `active`.

Add `HANDLERS[TaskKind.REPAIR]`, and the command `repair --site ID --owner OWNER --max-cost USD [--hint TEXT]`. Its help text says it makes paid AI calls.

`src/repair.py` is already on the list of modules that may import the AI gateway (T-402). Do not add any other module to that list.

### Fixture `changed_site`

The `needs_ai` site after a redesign: the same six invented jobs with the same `/p/<number>` links, but new tag and class names. Add `recipe_new.yaml` that reads the new layout and gives the same keys, and `recipe_wrong_keys.yaml` that reads it but takes the id from somewhere else, so every key differs.

## Tests

With the `db` fixture, `FakeAi`, prices set. Start with `needs_ai`: recipe approved, one collection done (six open vacancies). Then switch the fetcher to `changed_site`.

- A collection on the changed site fails with `structure_changed`. `failure_evidence` names that reason and holds no page text.
- `continuity_check`: 6 jobs with 6 known keys passes. 6 jobs with 0 known keys fails. 6 jobs with 3 known keys passes. 4 jobs is skipped. 3 known open vacancies is skipped.
- `start_repair` on a site with no active recipe raises. A cost above the cap raises.
- `start_repair` leaves the site's state and its active recipe unchanged.
- `run_repair` with a fake that submits `recipe_new`: the attempt is `succeeded`, a new version is `proposed`, version 1 is still `active`, and the site's state did not change.
- The first prompt the fake received contains the old recipe and the failure text.
- A fake that submits `recipe_wrong_keys`, then `recipe_new`: the second prompt mentions `continuity`, and the attempt succeeds on the second answer.
- A fake that only ever submits `recipe_wrong_keys`: `stopped_at_cap`, no usable proposal, and version 1 is still `active`.
- After approving the new version: version 1 is `superseded`, a collection gives `results`, and all six vacancies have `new_count == 0` (same keys, nothing reported as new).
- While the repair runs and waits for approval, a collection still uses version 1.
- A second `start_repair` while one is open raises.
- The worker runs a `repair` task through `HANDLERS`.

## Done when

- [x] `uv run pytest tests/test_repair.py tests/test_import_rules.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] `src/repair.py` is under 250 lines

## Not in this ticket

- Starting a repair automatically. Release 1 repairs only when a user asks
- The API route (T-603)
