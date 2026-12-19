# T-303 · API: pull

| | |
| --- | --- |
| Milestone | 3 · Stage S1 complete |
| Stage | S1 |
| Depends on | T-301, T-208, T-207 |
| Requirements | DEL-3, DEL-4, DEL-5, PRV-1, and the scraper's part of DEL-8 and DEL-9 (it supplies the site, `first_seen` and `last_seen`; Job Engine shows them) |
| Design | SDD 9.3, 10.2 |
| Size | Small |
| Network | No |

## Goal

Give Job Engine the one call it uses most: a watch's matching vacancies after a cursor.

## Files

- Change: `src/api.py`, `src/api_models.py`
- Create: `tests/test_api_pull.py`

## Build

### Shapes

```python
class VacancyOut(BaseModel):
    site_id: int
    vacancy_key: str
    key_strength: KeyStrength
    event: VacancyEvent
    status: VacancyStatus
    title: str
    url: str
    canonical_url: str
    company: str
    location: str | None
    description: str | None
    posting_id: str | None
    posted_at: str | None
    source_updated_at: str | None
    closes_at: str | None
    employment_type: str | None
    work_arrangement: str | None
    department: str | None
    pay: str | None
    language: str | None
    first_seen: datetime
    last_seen: datetime
    present_at_setup: bool
    changed_fields: list[str]
    recipe_version: int

class LastRunOut(BaseModel):
    run_id: int
    finished_at: datetime | None
    outcome: Outcome | None
    reason: Reason
    completeness: Completeness | None
    seen_count: int
    site_count: int | None

class PullOut(BaseModel):
    cursor: int
    has_more: bool
    vacancies: list[VacancyOut]
    coverage: Coverage
    last_run: LastRunOut | None
```

`Coverage` is the model from T-208. The field names and order of `VacancyOut` are exactly those of the example in SDD 10.2.

### Route

**`GET /v1/watches/{watch_id}/vacancies`**, returns `PullOut`.

| Query value | Rule |
| --- | --- |
| `owner_id` | Required. The `OwnerId` pattern |
| `cursor` | Whole number, 0 or more. Default 0 |
| `limit` | 1 to 500. Default 200 |

Call `pull(watch_id, owner_id, cursor, limit)`. `None` gives 404. A value outside the rules gives 400.

The answer never contains `owner_id`, criteria, or anything about another watch.

## Tests

Same set-up as T-301. Fill the site by running `collect_site` with the `simple_html` fixture fetcher.

- A pull with cursor 0 returns the 4 full vacancies, `has_more: false`, and coverage `collected 4, matched 4, held_back 0, incomplete 1`.
- Every vacancy has exactly the keys of the example in SDD 10.2.
- Pulling with the returned cursor returns no vacancies and the same cursor.
- `limit=2` returns `has_more: true`.
- `limit=0`, `limit=501` and `cursor=-1` return 400.
- Owner `u2` gets 404. Watch 9999 gets 404.
- A watch whose criteria have `role_keywords: ["working student"]` gets 2 vacancies, and `matched + held_back == collected`.
- The answer text does not contain the string `u1`.
- `last_run.outcome` is `results`.

## Done when

- [ ] `uv run pytest tests/test_api_pull.py` passes
- [ ] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Held-back titles (T-605)
- Changing criteria (T-509)
