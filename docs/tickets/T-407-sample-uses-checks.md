# T-407 · The sample uses the checks

| | |
| --- | --- |
| Milestone | 4 · AI set-up |
| Stage | S2 |
| Depends on | T-406, T-211, T-301, T-304 |
| Requirements | SET-2, SET-6 |
| Design | SDD 12.9 |
| Size | Medium |
| Network | No |

## Goal

From now on every sample comes with a check report, and a recipe that failed its checks cannot be approved.

## Files

- Change: `src/sample.py`, `src/recipes.py`, `src/api.py`, `src/cli.py`, `tests/test_sample.py`, `tests/test_api_recipes.py`, `tests/test_cli.py`, `tests/test_recipes.py`

## Build

### `src/sample.py`

```python
def store_validated(recipe_row: dict, report: ValidationReport,
                    pages: list[tuple[str, str, str]]) -> dict: ...
```

`store_validated` is the one place that writes a sample:

1. Build the sample dict in the shape of T-211: `jobs` is `report.sample`. `summary` holds `jobs_on_first_page`, `site_count`, `dropped` and `full_descriptions` from the report, `anchors_ok` (the result of the `anchors` check), `empty_marker_seen` (true when `report.unproven`) and `problems`. `problems` is the detail of every failed check.
2. `store_sample(recipe_row["id"], sample, report.model_dump(mode="json"))`.
3. `save_recorded_pages(...)`: the first `report.list_pages` pages get the role `list`, the rest get `detail`. The checks always read list pages first.
4. Return the sample.

Change `sample_recipe` so that steps 5 to 10 of T-211 become: `report = validate_recipe(recipe, site, recording)`, then `store_validated(row, report, recording.pages)`. The run record of kind `sample` stays. Its outcome is `results` when the report passed with jobs, `successful_empty` when it passed unproven, and `total_failure` / `validation_failed` when it failed.

### Approval rule

In `POST /v1/sites/{site_id}/recipes/{version}/decision` and in the `approve` command, before `decide_recipe`:

- The recipe has a `validation` report with `passed == false`: refuse. API: 409, "This recipe failed its checks and cannot be approved." Command: `error: this recipe failed its checks`.
- Rejecting is always allowed.

### Proven

In `src/recipes.py`, `decide_recipe` on approval already sets `proven = true`. Change it: when the stored validation has `unproven == true`, set `proven = false` instead. A recipe with no stored validation stays `proven = true`.

## Tests

- Update the T-211 tests to the new shape. The checks read two list pages, so the `simple_html` sample now has 5 jobs, and the recipe row has a `validation` report with `passed: true`.
- `recorded_pages` holds 7 rows for that recipe: 2 `list` and 5 `detail`.
- Update the `sample` test in `tests/test_cli.py`: it now prints 5 titles.
- A recipe with a wrong anchor: the stored validation has `passed: false`, the sample's `problems` names the anchor, and the sample run is `total_failure` / `validation_failed`.
- API: approving that recipe returns 409. Rejecting it returns 200.
- Command: `approve` on it returns 1.
- A passing recipe is approved as before, and `proven` is true.
- `empty_site`: the report is unproven, approval works, and `proven` is false.
- `store_validated` called directly with a report and three pages stores the sample, the report and three recorded pages.

## Done when

- [ ] `uv run pytest tests/test_sample.py tests/test_api_recipes.py tests/test_cli.py tests/test_recipes.py` passes
- [ ] `uv run python verify_s1.py` still passes
- [ ] `uv run ruff check src tests` reports no problems

## Not in this ticket

- What collection does with an unproven recipe (T-415)
- Plain analysis and AI set-up (T-408, T-411)
