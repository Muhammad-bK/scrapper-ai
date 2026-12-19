# T-208 · Pulling vacancies

| | |
| --- | --- |
| Milestone | 2 · Collection and vacancies |
| Stage | S1 |
| Depends on | T-205, T-206 |
| Requirements | DEL-4, DEL-5 |
| Design | SDD 9.3, 10.2 |
| Size | Medium |
| Network | No |

## Goal

Return one watch's matching vacancies after a cursor, with counts that show what was held back.

## Files

- Change: `src/vacancies.py`
- Create: `tests/test_vacancies_pull.py`

## Build

```python
class Coverage(BaseModel):
    collected: int
    matched: int
    held_back: int
    incomplete: int

class PullResult(BaseModel):
    cursor: int
    has_more: bool
    vacancies: list[dict]
    coverage: Coverage
    last_run: dict | None

def pull(watch_id: int, owner_id: str, cursor: int, limit: int = 200) -> PullResult | None: ...
def coverage(site_id: int, criteria: Criteria) -> Coverage: ...
def vacancy_matches(criteria: Criteria, row: dict) -> bool: ...
```

`vacancy_matches` calls `matches(...)` from `src/matching.py` with the row's `title`, `description`, `location`, `employment_type` and `work_arrangement`.

`pull`:
1. `watch = get_watch_for_owner(watch_id, owner_id)`. If it is `None`, return `None`.
2. Read up to `limit` rows of the watch's site with `change_seq > cursor`, ordered by `change_seq`.
3. Keep a row when `detail_state == 'full'` and `vacancy_matches(...)` is true. A row with `text_removed_at` set is never kept.
4. Each kept row becomes a dict with exactly the keys shown in SDD section 10.2. `event` is `"closed"` when `status == 'closed'`, otherwise the row's `last_event`. Times are ISO strings in UTC ending in `Z`.
5. `cursor` in the answer is the highest `change_seq` that was read, or the incoming cursor when nothing was read.
6. `has_more` is true when exactly `limit` rows were read.
7. `coverage = coverage(site_id, criteria)`.
8. `last_run` is the site's latest finished `collect` run as a dict with `run_id`, `finished_at`, `outcome`, `reason`, `completeness`, `seen_count`, `site_count`. `None` when there is none.

`coverage` looks at the site's vacancies with `status = 'open'`:

| Count | Meaning |
| --- | --- |
| `collected` | `detail_state` is `full` or `listed_only` |
| `matched` | `detail_state` is `full` and the row matches |
| `held_back` | `collected - matched` |
| `incomplete` | `detail_state` is `incomplete` |

`pull` only reads. It changes no row.

## Tests

With the `db` fixture. Set up a site with five vacancies by calling `apply_run_results` directly: four `full`, one `incomplete`.

- A watch with empty criteria and cursor 0: 4 vacancies, in `change_seq` order, `has_more` false, cursor equal to the highest `change_seq`.
- Pulling again with the returned cursor: 0 vacancies and the same cursor.
- Pulling again with cursor 0: the same 4 vacancies. A repeated pull is safe.
- A watch with `role_keywords=["working student"]`: 2 vacancies. Coverage is `collected 4, matched 2, held_back 2, incomplete 1`.
- For every test, `matched + held_back == collected`.
- `limit=2`: 2 rows read, `has_more` true. A second pull with the new cursor returns the rest.
- The cursor moves past rows that were read but not kept: with a watch that matches nothing, the answer has 0 vacancies and the cursor equals the highest `change_seq`.
- Another owner's id returns `None`.
- A vacancy set to `closed` by hand (also give it a new `change_seq`) arrives with `event == "closed"`.
- A `listed_only` vacancy is never returned, and is counted in `collected` and `held_back`.
- A vacancy dict has exactly the keys of the example in SDD 10.2.
- `last_run` is `None` before any run, and holds the latest collect run after one.

## Done when

- [ ] `uv run pytest tests/test_vacancies_apply.py tests/test_vacancies_pull.py` passes
- [ ] `uv run ruff check src tests` reports no problems
- [ ] `src/vacancies.py` is under 300 lines. If not, move `pull` and `coverage` to `src/delivery.py` and say so in the hand-off

## Not in this ticket

- The API route (T-303)
- Updating `last_match_at` (T-513)
- Held-back titles (T-605)
