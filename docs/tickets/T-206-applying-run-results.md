# T-206 · Applying run results to vacancies

| | |
| --- | --- |
| Milestone | 2 · Collection and vacancies |
| Stage | S1 |
| Depends on | T-201, T-204 |
| Requirements | VAC-2, VAC-3, VAC-4, VAC-5 |
| Design | SDD 8.6 |
| Size | Large |
| Network | No |

## Goal

Write what a run saw into the `vacancies` table: insert new jobs, refresh known ones, and never report an unchanged job as new.

## Files

- Create: `src/vacancies.py`, `tests/test_vacancies_apply.py`

## Build

```python
class SeenJob(BaseModel):
    key: str
    key_strength: KeyStrength
    fields: dict[str, str]
    list_fingerprint: str
    detail_fetched: bool    # a detail page was read in this run, or the recipe has no detail part
    detail_ok: bool         # that read worked

def known_vacancies(site_id: int) -> dict[str, dict]: ...
def apply_run_results(*, site_id: int, recipe_version: int, company_default: str,
                      seen: list[SeenJob], dropped: int, before_first_complete_run: bool,
                      now: datetime) -> RunCounts: ...
```

`known_vacancies` returns, per `vacancy_key`: `id`, `status`, `detail_state`, `list_fingerprint`, `detail_fetched_at`, `title`, `location`, `employment_type`, `pay`, `closes_at`.

`apply_run_results` runs in **one** transaction and starts with `SELECT pg_advisory_xact_lock(724100)`.

For each `SeenJob`:

1. **New detail state.**
   - `detail_fetched and detail_ok`: `full` when the description has at least `scraper_min_description_chars` characters, else `incomplete`.
   - `detail_fetched and not detail_ok`: `incomplete`.
   - not fetched: for a known vacancy keep its stored state; for a new one, `listed_only`.
2. **A key that is not in the table:** insert it. `first_seen = last_seen = now`. `last_event = 'new'`. `present_at_setup = before_first_complete_run`. `change_seq = nextval('vacancy_change_seq')`. `detail_fetched_at = now` when a detail was fetched.
3. **A known key:** set `last_seen = now` and `missed_runs = 0`. Update the list-level columns and `list_fingerprint`. When a detail was fetched and worked, update every field column and `detail_fetched_at`. When it was not fetched, leave the stored description and other detail columns alone.
4. **A known vacancy that becomes `full` for the first time** (its stored state was not `full` and the new one is): also set `last_event = 'new'` and take a new `change_seq`.
5. In every other case of a known key, `change_seq` and `last_event` stay as they are.

Column mapping:

| Field | Column |
| --- | --- |
| `title`, `url`, `description`, `location`, `posting_id`, `posted_at`, `closes_at`, `employment_type`, `work_arrangement`, `department`, `pay`, `language` | Same name |
| `updated_at` | `source_updated_at` |
| `company` | `company`, or `company_default` when the field is empty |
| — | `canonical_url = canonical_url(url)` |

Returns `RunCounts` with `seen = len(seen) + dropped`, `new` = rows that took a new `change_seq` with event `new`, and `incomplete` = jobs whose new state is `incomplete`, plus `dropped`. Leave `changed` and `closed` at 0.

This ticket does not close vacancies and does not flag changes. Those arrive in T-504 and T-505.

## Tests

With the `db` fixture, a site, and a helper that builds `SeenJob` objects:

- Three new jobs with full descriptions: 3 rows, all `open`, `full`, `last_event = new`, three different `change_seq` values in rising order, `first_seen == last_seen`.
- The same three applied again one hour later: `last_seen` moved, `first_seen` did not, `change_seq` did not change, and `RunCounts.new == 0`.
- A job with a 50-character description is stored as `incomplete` and counted in `incomplete`.
- A job with `detail_fetched=True, detail_ok=False` is `incomplete`.
- A new job with `detail_fetched=False` is `listed_only`, with no description.
- A `listed_only` job that later arrives with a full description becomes `full`, with `last_event = new` and a higher `change_seq`.
- A `full` job seen again with `detail_fetched=False` keeps its description and its state.
- `before_first_complete_run=True` sets `present_at_setup` on inserted rows. `False` does not.
- A job with no `company` field gets `company_default`.
- A job with `updated_at` stores it in `source_updated_at`.
- `dropped=2` adds 2 to both `seen` and `incomplete`.
- `known_vacancies` returns one entry per stored key.
- Two calls for two different sites leave each site's rows alone.

## Done when

- [x] `uv run pytest tests/test_vacancies_apply.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] The whole function is one transaction, and the advisory lock is its first statement

## Not in this ticket

- Change flags (T-504), closing and return (T-505)
- Pulling (T-208)
- Fetching anything
