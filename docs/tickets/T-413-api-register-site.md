# T-413 · API: register a site

| | |
| --- | --- |
| Milestone | 4 · AI set-up |
| Stage | S2 |
| Depends on | T-412, T-305 |
| Requirements | REG-1, REG-5, DEL-1, PRV-1, and the scraper's part of REG-2 (it takes any URL Job Engine routes to it) |
| Design | SDD 12.1, 10.1 |
| Size | Medium |
| Network | No |

## Goal

Let Job Engine add a careers URL for a user. A site the scraper already holds is reused.

## Files

- Change: `src/api.py`, `src/api_models.py`, `src/sites.py`, `docs/openapi.json`
- Create: `tests/test_api_register.py`

## Build

### Shapes

```python
class RegisterSiteRequest(BaseModel):          # extra="forbid"
    owner_id: OwnerId
    url: str = Field(max_length=2000)
    name: str | None = Field(default=None, max_length=200)
    criteria: Criteria = Criteria()
    extra_hosts: list[str] = Field(default_factory=list, max_length=5)
    interval_seconds: int | None = Field(default=None, ge=3600, le=604800)

class RegisterSiteOut(BaseModel):
    site_id: int
    watch_id: int
    site_state: SiteState
    state_reason: str | None
    already_known: bool
    task_id: int | None
```

### `src/sites.py`

```python
def register_site(owner_id: str, url: str, name: str | None, criteria: Criteria,
                  extra_hosts: list[str], interval_seconds: int | None) -> dict: ...
```

In one transaction:

1. `clean = normalize_site_url(url)`. `parse_target(clean)` must accept it, and `is_public_ip` must not be false for a host that is written as an address. A bad URL raises `ValueError("that URL cannot be used")`.
2. Look the site up by `clean`.
3. **Known site:** add the watch. If this owner already has a watch on it, update that watch's criteria and interval, and return it. `already_known = True`. The site's recipe is reused, and no new approval is needed.
   - When the site's state is `registered` or `unsupported`, it has no working recipe yet, and registering it again is how a user tries again: add `extra_hosts` to `allowed_hosts` (the same checks as for a new site, at most 10 hosts in total, more raises `ValueError`), set the state to `registered`, clear `state_reason`, and `enqueue(TaskKind.ASSESS, site_id)`. A `None` from `enqueue` is fine: an assessment is already waiting.
   - In every other state, `extra_hosts` is ignored and no task is queued.
4. **New site:** `allowed_hosts` is the URL's host plus `extra_hosts`, lower case, without duplicates. Every extra host must pass `parse_target("https://<host>/")`. `name` defaults to the host. Create the site as `registered`, add the watch, and `enqueue(TaskKind.ASSESS, site_id)`.
5. A site that was `retired` or `paused` and now has an active watch again becomes `active` when it has an active recipe, otherwise `registered`.
6. Return `site_id`, `watch_id`, `site_state`, `state_reason`, `already_known`, `task_id`.

### Route

**`POST /v1/sites`**, returns `RegisterSiteOut`. Status 201 for a new site, 200 for a known one. A `ValueError` gives 400 with code `invalid_request`.

The answer for a known site never shows who else watches it, or how many do.

Run `uv run python -m src.cli export-openapi` and commit `docs/openapi.json`.

## Tests

- A new URL returns 201, `already_known: false`, state `registered`, and an `assess` task exists.
- The stored URL is the normalised one: `HTTPS://Careers.Example.test/jobs/?utm_source=x#top` is stored as `https://careers.example.test/jobs`.
- A second owner registering the same URL, written differently, returns 200, `already_known: true`, the same `site_id`, and a new `watch_id`. No second `assess` task: the first one is still queued.
- When the site is `active`, the second owner's answer shows `active`, and a pull for the new watch with cursor 0 returns the site's vacancies at once.
- The same owner registering again returns the same `watch_id`, with the criteria updated.
- `extra_hosts: ["api.example.test"]` is stored in `allowed_hosts`.
- An `unsupported` site registered again with `extra_hosts: ["jobs.example.test"]`: the host is added, the state is `registered`, `state_reason` is empty, and an `assess` task is queued.
- An `active` site registered again with `extra_hosts`: `allowed_hosts` did not change, and no task is queued.
- `http://127.0.0.1/jobs`, `ftp://example.test/`, and `https://user:pw@example.test/` return 400.
- Criteria with an unknown key return 400. A list of 51 keywords returns 400.
- `interval_seconds: 60` returns 400.
- The answer for a known site contains no other owner's id.
- The contract test passes with the new file.

## Done when

- [x] `uv run pytest tests/test_api_register.py tests/test_contract.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Listing sites (T-604)
- Changing or removing a watch (T-509)
- Routing a URL to a board connector. Job Engine does that before it calls the scraper (REG-2)
