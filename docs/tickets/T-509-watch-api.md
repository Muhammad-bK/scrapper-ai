# T-509 · API: change, pause and remove a watch

| | |
| --- | --- |
| Milestone | 5 · Schedule and life cycle |
| Stage | R1 |
| Depends on | T-413, T-502 |
| Requirements | REG-6, COL-6, DEL-1, PRV-2 |
| Design | SDD 13.4, 10.1 |
| Size | Medium |
| Network | No |

## Goal

Let a user change what a watch shares, how often its site is collected, pause it, resume it, or remove it. Removing a watch deletes its criteria.

## Files

- Change: `src/sites.py`, `src/api.py`, `src/api_models.py`, `docs/openapi.json`
- Create: `tests/test_api_watch.py`

## Build

### `src/sites.py`

```python
def update_watch(watch_id: int, owner_id: str, *, criteria: Criteria | None = None,
                 interval_seconds: int | None = None, clear_interval: bool = False,
                 status: WatchStatus | None = None) -> dict | None: ...
def delete_watch(watch_id: int, owner_id: str) -> bool: ...
def refresh_site_after_watch_change(site_id: int) -> None: ...
```

`update_watch` returns `None` when the watch does not belong to the owner. It changes only the values that were given. `clear_interval` sets the watch's interval back to "no wish".

`delete_watch` deletes the row, with its criteria, and returns whether a row was deleted.

Both call `refresh_site_after_watch_change(site_id)` in the same transaction:

| The site now has | Site state before | Site state after |
| --- | --- | --- |
| No watch at all | any | `retired` |
| Watches, but none active | `active` or `needs_attention` | `paused` |
| At least one active watch | `paused` or `retired` | `active` if it has an active recipe, else `registered` |
| At least one active watch | anything else | unchanged |

It also writes `sites.interval_seconds = site_interval(site_id)`. When the new interval would make the next run earlier, it moves `next_run_at` to `last finish + new interval`, never into the past.

A `retired` site keeps its recipes and its vacancies. They follow the normal retention rules, and the site can come back when someone watches it again (T-413).

### Shapes

```python
class UpdateWatchRequest(BaseModel):            # extra="forbid"
    owner_id: OwnerId
    criteria: Criteria | None = None
    interval_seconds: int | None = Field(default=None, ge=3600, le=604800)
    clear_interval: bool = False
    status: WatchStatus | None = None

class WatchOut(BaseModel):
    watch_id: int
    site_id: int
    status: WatchStatus
    criteria: Criteria
    interval_seconds: int | None
    site_state: SiteState
    site_interval_seconds: int
    cursor_reset: bool
```

### Routes

**`PATCH /v1/watches/{watch_id}`**, returns `WatchOut`. Not the owner's watch: 404.

`cursor_reset` is true when the criteria were changed. It tells Job Engine to set this watch's cursor back to 0, so that jobs the old criteria held back can arrive.

**`DELETE /v1/watches/{watch_id}?owner_id=...`**, returns 204 with no body. Not the owner's watch: 404. A second delete: 404.

Run `export-openapi` and commit the file.

## Tests

With the `db` fixture, one active site, owners `u1` and `u2` both watching it.

- Changing criteria returns `cursor_reset: true`. A pull with cursor 0 now uses the new criteria.
- Changing only the interval returns `cursor_reset: false`.
- `u1` asks for 7,200 seconds and `u2` for nothing: `site_interval_seconds == 7200`. `u1` clears it: back to the default.
- `interval_seconds: 60` returns 400.
- Pausing `u1`: the site stays `active`, because `u2` is active. Pausing `u2` as well: the site is `paused`, and `due_sites` leaves it out.
- Resuming `u1`: the site is `active` again.
- A paused watch can still be pulled with its cursor.
- Deleting `u1`'s watch: 204. The row is gone, and so are its criteria. `u2` is not affected.
- Deleting the last watch: the site is `retired`. Its vacancies and recipes still exist.
- `u2` patching or deleting `u1`'s watch: 404, and nothing changed.
- Criteria with an unknown key: 400.
- A shorter interval pulls `next_run_at` earlier, and never before now.

## Done when

- [x] `uv run pytest tests/test_api_watch.py tests/test_contract.py tests/test_scheduler.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Removing everything of one owner at once (T-510)
- Deleting a site
