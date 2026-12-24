# T-510 · Removing an owner

| | |
| --- | --- |
| Milestone | 5 · Schedule and life cycle |
| Stage | R1 |
| Depends on | T-509, T-401 |
| Requirements | PRV-2, PRV-1 |
| Design | SDD 13.4 |
| Size | Small |
| Network | No |

## Goal

Remove everything the scraper holds for one owner, in one call. Job Engine calls this when a user's account is deleted.

## Files

- Change: `src/sites.py`, `src/api.py`, `src/api_models.py`, `docs/openapi.json`
- Create: `tests/test_owner_removal.py`

## Build

```python
def remove_owner(owner_id: str) -> dict: ...
```

In one transaction:

1. Delete every row in `watches` with this `owner_id`. Remember the site ids.
2. In `ai_attempts` where `requested_by = owner_id`: set `hint = NULL` and `requested_by = 'removed'`.
3. In `recipes` where `decided_by = owner_id`: set `decided_by = 'removed'`.
4. Call `refresh_site_after_watch_change` for each remembered site.
5. Return `{"watches_deleted": n, "attempts_cleared": n, "recipes_cleared": n, "sites_retired": n}`.

These three tables are the only places that hold an owner id. Check that with the test below, so a later table cannot be forgotten.

What stays: sites, recipes, vacancies, runs and cost records. They describe public websites, not the person.

### Route

**`DELETE /v1/owners/{owner_id}`**, returns the counts with status 200. The path value must fit the `OwnerId` pattern, otherwise 400. Calling it again returns zeros. An owner the scraper never saw returns zeros too: the answer must not show whether an owner existed.

Run `export-openapi` and commit the file.

## Tests

With the `db` fixture. Owner `u1` watches two sites, `u2` watches one of them. `u1` approved a recipe and started an AI attempt with a hint.

- After removal: no row in `watches` has `u1`. The counts in the answer are right.
- The site only `u1` watched is `retired`. The shared site is unchanged, and `u2` can still pull.
- The attempt's hint is `NULL` and `requested_by` is `removed`. The recipe's `decided_by` is `removed`.
- A second call returns all zeros, with status 200.
- An unknown owner returns all zeros, with status 200.
- `owner id!` in the path returns 400.
- 401 without a token.
- **No owner id is left anywhere.** Use a rare marker as the owner id. After removal, loop over every table and every text or JSON column in the database (read them from `information_schema.columns`) and assert the marker is in none of them.
- **No new place holds owner ids.** Assert that the only columns named `owner_id`, `requested_by` or `decided_by` in the schema are the three known ones. If a migration adds another, this test fails and this ticket's function must be extended.

## Done when

- [x] `uv run pytest tests/test_owner_removal.py tests/test_contract.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Deleting data in Job Engine. Job Engine does that itself
- Logs. Owner ids are never written to logs (T-005)
