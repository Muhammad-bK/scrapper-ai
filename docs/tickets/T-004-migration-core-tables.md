# T-004 · Migration 0001: core tables

| | |
| --- | --- |
| Milestone | 0 · Foundation |
| Stage | S1 |
| Depends on | T-003 |
| Requirements | SEC-5, PRV-1 (the tables hold only an opaque owner id and shared criteria) |
| Design | SDD 4.1 to 4.4 |
| Size | Small |
| Network | No |

## Goal

Create every table the scraper needs except the two AI tables.

## Files

- Create: `db/migrations/0001_core.sql`, `tests/test_schema.py`
- Delete: `db/migrations/.gitkeep`

## Build

1. Copy the SQL block from SDD section 4.4 into `db/migrations/0001_core.sql` **exactly**. Do not rename a table or a column. Do not add or drop one. Do not change a `CHECK` list.
2. Put a three-line comment at the top: what the file creates, and that an applied migration is never edited.

## Tests

All tests use the `db` fixture.

- These tables exist: `sites`, `watches`, `recipes`, `runs`, `vacancies`, `tasks`, `recorded_pages`, `fetch_counters`, `robots_cache`, `service_state`.
- The sequence `vacancy_change_seq` exists.
- `service_state` has one row with key `stop_all` and value `false`.
- Inserting a site with `state = 'broken'` fails with a check violation.
- Inserting a watch with `owner_id = 'a b'` fails with a check violation.
- Two recipes with `state = 'active'` for one site fail with a unique violation.
- Two tasks with the same `site_id` and `kind`, both `queued`, fail with a unique violation. A third with state `done` succeeds.
- Deleting a site deletes its watches, recipes, runs, vacancies and tasks.

## Done when

- [ ] `uv run pytest tests/test_schema.py` passes
- [ ] `uv run python -m src.migrate --status` shows `0001_core.sql`
- [ ] The SQL in the file and in SDD 4.4 are the same, statement for statement

## Not in this ticket

- `ai_attempts` and `ai_calls` (T-401)
- Any Python code that reads or writes these tables
