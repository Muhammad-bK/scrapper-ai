# T-401 · Migration: AI tables

| | |
| --- | --- |
| Milestone | 4 · AI set-up |
| Stage | S2 |
| Depends on | T-004, T-006 |
| Requirements | SET-10 |
| Design | SDD 4.5 |
| Size | Small |
| Network | No |

## Goal

Add the two tables that record AI attempts and AI calls, and the word lists that go with them.

## Files

- Create: `db/migrations/0002_ai.sql`, `tests/test_migration_ai.py`
- Change: `src/models.py` (three new word lists)

## Build

1. Copy the SQL of SDD section 4.5 into `db/migrations/0002_ai.sql`, exactly as written. Do not change `0001_core.sql`.
2. Add three `StrEnum` classes to `src/models.py`:

| Class | Values |
| --- | --- |
| `AttemptKind` | `setup`, `repair` |
| `AttemptState` | `running`, `succeeded`, `failed`, `stopped_at_cap` |
| `AiCallStatus` | `reserved`, `settled`, `failed`, `uncertain` |

## Tests

With the `db` fixture:

- Both tables exist after `migrate()`.
- An `ai_attempts` row with `kind = 'other'` is refused. So is `state = 'other'`.
- An `ai_calls` row with `status = 'other'` is refused.
- Deleting a site deletes its attempts and calls.
- Deleting a recipe sets `ai_attempts.recipe_id` to `NULL`.
- Each of the three new enums has exactly the values of its database check. Read the check with the same helper T-006 uses.
- `schema_migrations` holds two rows.

## Done when

- [ ] `uv run pytest tests/test_migration_ai.py tests/test_word_lists.py` passes
- [ ] `uv run ruff check src tests` reports no problems
- [ ] `0001_core.sql` is unchanged

## Not in this ticket

- Any code that writes to these tables (T-403)
