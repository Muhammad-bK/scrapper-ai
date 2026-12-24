# T-415 · Unproven recipes

| | |
| --- | --- |
| Milestone | 4 · AI set-up |
| Stage | S2 |
| Depends on | T-407, T-207 |
| Requirements | COL-4, SET-2, SET-6 |
| Design | SDD 12.8 |
| Size | Medium |
| Network | No |

## Goal

A recipe that was approved on a site with no jobs has never read a real job. When it first finds jobs, hold them until a user has looked at a sample.

## Files

- Change: `src/collect.py`, `src/recipes.py`
- Create: `tests/test_unproven.py`, `data/fixtures/empty_then_jobs/` (hand-made)

## Build

### `src/recipes.py`

```python
def latest_recipe(site_id: int) -> dict | None: ...     # the highest version of the site
```

### `src/collect.py`

After the list pass, when the active recipe has `proven == false` **and** the list pass found at least one job:

1. Do not call `apply_run_results`. No vacancy is written, and nothing is delivered.
2. Finish the run with outcome `skipped`, reason `validation_failed`, `complete = false`, and the detail "Jobs were found by a recipe that was approved on an empty page. A sample waits for approval." Record `seen_count`.
3. Look at `latest_recipe(site_id)`:

| Latest version is | Do |
| --- | --- |
| The active, unproven recipe itself | Go on with step 4 |
| `superseded` (the unproven recipe was restored by a rollback) | Go on with step 4 |
| `proposed` | Nothing more. A sample is already waiting |
| `rejected` | Nothing more. Set `state_reason` to "The sample was rejected. Load a new recipe or start a repair." |

4. Save a copy of the active recipe as a new version: `save_recipe(site_id, recipe, origin)` with the same origin. Queue a sample for it: `enqueue(TaskKind.SAMPLE, site_id, {"version": new_version})`. Set the site to `awaiting_approval`.

When the unproven recipe finds **no** job, the run goes on as usual and ends as `successful_empty`.

When the user approves the new version, `decide_recipe` makes it `active` and `proven` (its sample now has jobs), the unproven one becomes `superseded`, and the site becomes `active`. The next run delivers the jobs. Nothing changes in `decide_recipe` for this.

`present_at_setup` for those jobs: the site had complete runs before (the empty ones), so they are **not** marked as present at set-up. They really are new.

## Tests

Fixture `empty_then_jobs`: the same URL in two states, an empty page with a marker, and a page with three invented jobs. Build two fetchers from it.

With the `db` fixture:

- Sample and approve the recipe on the empty state: `proven` is false.
- A run on the empty state: `successful_empty`, complete.
- A run on the jobs state: outcome `skipped` / `validation_failed`, `seen_count == 3`, no row in `vacancies`, a new `proposed` version exists, a `sample` task is queued, and the site is `awaiting_approval`.
- A second run on the jobs state while the proposal waits: `skipped`, and no further version is created.
- Run the sample with the jobs fetcher and approve: the new version is `active` and `proven`, the old one `superseded`.
- The next run: `results`, 3 vacancies, all with `present_at_setup == false`. A pull returns them.
- Rejecting the proposal instead: the next run is `skipped`, no new version is created, and `state_reason` mentions the rejection.
- A proven recipe is not affected: the T-207 tests still pass.

## Done when

- [x] `uv run pytest tests/test_unproven.py tests/test_collect.py` passes
- [x] `uv run python verify_s1.py` still passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Repair (T-602)
