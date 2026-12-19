# T-601 · Recipe versions and rollback

| | |
| --- | --- |
| Milestone | 6 · Repair, status and deployment |
| Stage | R1 |
| Depends on | T-407, T-511 |
| Requirements | RCP-8 |
| Design | SDD 14 |
| Size | Small |
| Network | No |

## Goal

Let a user see a site's recipe versions and go back to the one that was live before.

## Files

- Change: `src/recipes.py`, `src/api.py`, `src/api_models.py`, `src/cli.py`, `docs/openapi.json`, `tests/test_isolation.py`
- Create: `tests/test_rollback.py`

## Build

### `src/recipes.py`

```python
def list_recipes(site_id: int) -> list[dict]: ...
def rollback_recipe(site_id: int, version: int, owner_id: str) -> dict: ...
```

`list_recipes` returns every version, newest first, without `body`, `sample` and `validation`.

`rollback_recipe`, in one transaction, with the site row locked:

1. The target version must exist: otherwise `ValueError("recipe not found")`.
2. The target must be `superseded`. That means it was approved once. Otherwise `ValueError("only a version that was live before can be restored")`.
3. The current `active` recipe, if any, becomes `superseded`.
4. The target becomes `active`, with `decided_at = now()` and `decided_by = owner_id`. `proven` keeps its value.
5. The site's state becomes `active`, `consecutive_failures = 0`, and `next_run_at = now()`.
6. Return the target row.

No sample is needed: this version was approved before. Its recorded pages are still stored.

Vacancies are not touched. Their keys stay the same as long as both versions read the same posting ids or URLs.

### Routes

**`GET /v1/sites/{site_id}/recipes?owner_id=...`** returns `{"recipes": [RecipeSummary, ...]}`.

```python
class RecipeSummary(BaseModel):
    version: int
    state: RecipeState
    origin: RecipeOrigin
    proven: bool
    created_at: datetime
    decided_at: datetime | None
```

**`POST /v1/sites/{site_id}/recipes/{version}/rollback`**, body `{"owner_id": ...}`, returns `DecisionOut` (from T-301) with a `collect` task id. The route first looks the version up with `get_recipe`: an unknown version gives 404 `not_found`. After that, a `ValueError` from `rollback_recipe` gives 409.

Command: `rollback --site ID --version N --owner OWNER`.

Add both routes to `CASES` in `tests/test_isolation.py`. Run `export-openapi` and commit the file.

## Tests

With the `db` fixture. Approve version 1, then version 2.

- `list_recipes` shows version 2 `active` and version 1 `superseded`, newest first, with no `body` key.
- Rolling back to version 1: version 1 is `active`, version 2 is `superseded`, the site is `active`, and a collect task is queued.
- Rolling back to a `rejected` version: 409. To a `proposed` version: 409. To the `active` version: 409. To version 99: 404.
- A site in `needs_attention` becomes `active` after a rollback, with the failure count at 0.
- Rolling back twice (1, then 2 again) works. At no point are two versions `active`.
- The vacancies of the site are unchanged by a rollback.
- Owner `u2` gets 404 on both routes.
- The command prints the new active version.

## Done when

- [ ] `uv run pytest tests/test_rollback.py tests/test_isolation.py tests/test_contract.py` passes
- [ ] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Deleting versions
- Repair (T-602)
