# T-605 · API: held-back titles

| | |
| --- | --- |
| Milestone | 6 · Repair, status and deployment |
| Stage | R1 |
| Depends on | T-208, T-511 |
| Requirements | DEL-7, DEL-4 |
| Design | SDD 15 |
| Size | Small |
| Network | No |

## Goal

Let a user see which jobs the filter did not send, and why. This is how a too-strict filter gets noticed.

## Files

- Change: `src/matching.py`, `src/vacancies.py`, `src/api.py`, `src/api_models.py`, `docs/openapi.json`, `tests/test_isolation.py`
- Create: `tests/test_held_back.py`

## Build

### `src/matching.py`

```python
def first_failed_check(criteria: Criteria, title: str, description: str | None,
                       location: str | None, employment_type: str | None,
                       work_arrangement: str | None) -> str | None: ...
```

Returns the name of the first check that fails, in the order of SDD 9.2: `role`, `excluded_title`, `location`, `employment_type`. Returns `None` when the vacancy matches. Rewrite `matches` as `first_failed_check(...) is None`, so the two can never disagree.

### `src/vacancies.py`

```python
def held_back(watch_id: int, owner_id: str, limit: int = 100, offset: int = 0) -> dict | None: ...
```

1. The watch must belong to the owner, otherwise `None`.
2. Look at the site's `open` vacancies whose `detail_state` is `full` or `listed_only`, ordered by `last_seen` newest first, then by id.
3. A vacancy is held back when:
   - it is `listed_only`: the reason is `not_fetched` (the site is above the size limit and this title did not qualify), or
   - it is `full` and `first_failed_check` names a check: that name is the reason.
4. Return `{"total": <all held back>, "items": [...]}`. Each item has `title`, `url`, `location`, `first_seen` and `reason`. Apply `offset` and `limit` to the items.

`total` must equal the `held_back` number of the pull's coverage for the same watch. A test checks that.

No description is returned. Titles and links are enough to judge the filter.

### Route

**`GET /v1/watches/{watch_id}/held-back?owner_id=...&limit=100&offset=0`**. `limit` is 1 to 500, `offset` is 0 or more. `None` gives 404.

Add the route to `CASES` in `tests/test_isolation.py`. Run `export-openapi` and commit the file.

## Tests

- `first_failed_check` returns each of the four names in a case built for it, and `None` for a match.
- For 30 hand-made combinations, `matches(...)` equals `first_failed_check(...) is None`.
- With the `simple_html` site and a watch on `working student`: the held-back list has the 2 full jobs that do not match, each with the reason `role`.
- `total` equals `coverage.held_back` of a pull for the same watch. Check this for three different criteria.
- A `listed_only` vacancy appears with the reason `not_fetched`.
- An `incomplete` vacancy does not appear. It is counted as incomplete, not as held back.
- A closed vacancy does not appear.
- A watch with empty criteria on a site that is fully fetched: `total == 0`.
- `limit` and `offset` page through the items, and `total` stays the same.
- No item has a `description` key.
- Owner `u2` gets 404.

## Done when

- [x] `uv run pytest tests/test_held_back.py tests/test_matching.py tests/test_vacancies_pull.py tests/test_isolation.py tests/test_contract.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Changing the filter rules
- Sending a held-back job anyway. The user changes the criteria instead (T-509)
