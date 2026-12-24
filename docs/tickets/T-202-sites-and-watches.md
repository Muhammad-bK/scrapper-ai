# T-202 · Sites, watches and shared criteria

| | |
| --- | --- |
| Milestone | 2 · Collection and vacancies |
| Stage | S1 |
| Depends on | T-004, T-006, T-201 |
| Requirements | PRV-1, DEL-1 |
| Design | SDD 4.1, 9.1 |
| Size | Medium |
| Network | No |

## Goal

Store sites and watches, and define the search criteria a watch may share. The scraper keeps nothing else about a user.

## Files

- Change: `src/models.py` (add `Criteria`)
- Create: `src/sites.py`, `tests/test_sites.py`

## Build

### `Criteria` in `src/models.py`

Copy the model from SDD section 9.1. Add one validator that runs on every list field:

1. Strip each entry. Drop empty entries.
2. Drop an entry that repeats an earlier one, ignoring case.
3. More than 50 entries, or an entry longer than 80 characters, raises `ValueError`.

### `src/sites.py`

All functions use `connection()` from `src/db.py` and parameterised SQL.

```python
def create_site(url: str, name: str, allowed_hosts: list[str]) -> int: ...
def get_site(site_id: int) -> dict | None: ...
def find_site_by_url(url: str) -> dict | None: ...
def set_site_state(site_id: int, state: SiteState, reason: str | None = None) -> None: ...
def create_watch(site_id: int, owner_id: str, criteria: Criteria) -> int: ...
def get_watch(watch_id: int) -> dict | None: ...
def get_watch_for_owner(watch_id: int, owner_id: str) -> dict | None: ...
def active_watches(site_id: int) -> list[dict]: ...
def owner_watches_site(site_id: int, owner_id: str) -> bool: ...
def is_stopped(site_id: int) -> bool: ...
```

- `create_site` stores `normalize_site_url(url)`. `allowed_hosts` is lower-cased and de-duplicated, and the host of the URL is added if it is missing. So an empty list is fine as input: the stored list always holds at least the URL's own host. A URL that already exists raises `ValueError("site already exists")`.
- `find_site_by_url` normalises its argument first.
- `set_site_state` also sets `state_reason` and `updated_at = now()`.
- `create_watch` stores `criteria.model_dump()`. A second watch for the same site and owner raises `ValueError("watch already exists")`. An `owner_id` that does not fit `^[A-Za-z0-9_-]{1,64}$` raises `ValueError` before any SQL runs.
- `get_watch_for_owner` returns `None` when the watch exists but belongs to someone else.
- `active_watches` returns watches with `status = 'active'`. Each row's `criteria` is returned as a `Criteria` object under the key `criteria`.
- `owner_watches_site` is true when the owner has a watch on the site, whatever its status.
- `is_stopped` is true when `sites.stopped` is true or `service_state.stop_all` is `true`.

`owner_id` is an opaque id chosen by Job Engine. Do not add a column or a parameter for a name, an email, a CV, or anything else about a person.

## Tests

`Criteria`:
- `Criteria()` has seven empty or `None` fields.
- `role_keywords=[" Python ", "python", ""]` becomes `["Python"]`.
- 51 entries raise. An 81-character entry raises.
- An unknown field such as `email` is rejected.

With the `db` fixture:
- `create_site("https://A.example.test/careers/", "A", [])` returns an id, and `get_site` shows the normalised URL and `allowed_hosts == ["a.example.test"]`.
- Creating the same URL again, written differently, raises.
- `find_site_by_url` finds it by a differently written URL.
- `set_site_state` changes the state and the reason.
- `create_watch` then `get_watch` returns the criteria that were stored.
- A second watch for the same owner raises. A watch for another owner works.
- `owner_id="a b"` raises `ValueError`.
- `get_watch_for_owner(watch_id, "someone-else")` returns `None`.
- `active_watches` leaves out a watch whose status was set to `paused`.
- `owner_watches_site` stays true for that paused watch, and is false for an owner with no watch.
- `is_stopped` follows both switches.

## Done when

- [x] `uv run pytest tests/test_sites.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] Every SQL statement passes its values as parameters. No value is put into SQL text with an f-string or `%` formatting

## Not in this ticket

- API routes for sites and watches (T-413, T-509)
- Changing or deleting a watch (T-509)
