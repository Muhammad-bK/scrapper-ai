# T-504 · Change flags

| | |
| --- | --- |
| Milestone | 5 · Schedule and life cycle |
| Stage | R1 |
| Depends on | T-206, T-208 |
| Requirements | VAC-6, VAC-3 |
| Design | SDD 13.1 |
| Size | Medium |
| Network | No |

## Goal

When a job's title, location, contract type, pay or closing date changes, tell Job Engine which fields changed. Nothing else counts as a change.

## Files

- Change: `src/vacancies.py`
- Create: `tests/test_change_flags.py`

## Build

```python
WATCHED_FIELDS = ("title", "location", "employment_type", "pay", "closes_at")

def changed_watched_fields(stored: dict, new_fields: dict[str, str], detail_read: bool) -> list[str]: ...
```

`changed_watched_fields` is pure. A field is changed when **all** of these hold:

1. The stored value is not empty.
2. The new value is not empty.
3. The two differ after trimming and collapsing white space. Letter case matters.
4. The new value was really read in this run: `title` and `location` when they come from the list; any field when `detail_read` is true.

A value that appears where none was stored is saved quietly. A value that is missing in this run keeps the stored one. Neither is a change.

In `apply_run_results`, for a known vacancy whose stored `detail_state` is `full` and whose status is `open`:

- `changed = changed_watched_fields(...)`.
- If the list is not empty: update the columns, set `changed_fields = changed`, `last_event = 'changed'`, take a new `change_seq`, and add 1 to `counts.changed`.
- If it is empty: behave as before. `changed_fields` keeps its old value.

`known_vacancies` already returns the five stored values (T-206).

A vacancy that is not yet `full` is updated quietly. It was never delivered, so there is nothing to flag. When it becomes `full`, it is delivered as `new` with empty `changed_fields`.

A change in the description, or in any field outside the five, is stored without an event.

## Tests

Pure function:
- Title "A" to "B": `["title"]`.
- Location and pay both change: both names, in the order of `WATCHED_FIELDS`.
- "Munich " to "Munich": no change.
- "munich" to "Munich": a change.
- Stored empty, new "Berlin": no change.
- Stored "Berlin", new missing: no change.
- `employment_type` differs but `detail_read` is false: no change.

With the `db` fixture:
- A full vacancy whose list title changes in the next run: `last_event == 'changed'`, `changed_fields == ['title']`, a higher `change_seq`, and `counts.changed == 1`.
- A pull after the old cursor returns it with event `changed` and the new title.
- A run with no change afterwards: `change_seq` stays, and a pull returns nothing.
- Only the description changes: the new text is stored, `change_seq` stays.
- A `listed_only` vacancy whose title changes: updated, no event.
- `closes_at` changes on the detail page, and the detail was fetched: flagged.
- Two changes in two runs: `changed_fields` holds only the latest ones.
- The T-206 and T-208 tests still pass.

## Done when

- [x] `uv run pytest tests/test_change_flags.py tests/test_vacancies_apply.py tests/test_vacancies_pull.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Closing and return (T-505)
- Deciding whether a change matters to the user. Job Engine does that
