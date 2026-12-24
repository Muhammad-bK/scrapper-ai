# T-003 · Database access, migration runner and test database

| | |
| --- | --- |
| Milestone | 0 · Foundation |
| Stage | S1 |
| Depends on | T-002 |
| Requirements | SEC-5 (own database) |
| Design | SDD 4, 18 |
| Size | Medium |
| Network | No. Needs a local PostgreSQL 17 |

## Goal

Give the project one way to open a database connection, one way to apply numbered SQL files, and a test fixture that works on a throwaway database.

## Files

- Create: `src/db.py`, `src/migrate.py`, `db/migrations/.gitkeep`, `tests/conftest.py`, `tests/test_migrate.py`

## Build

### `src/db.py`

```python
@contextmanager
def connection(url: str | None = None) -> Iterator[psycopg.Connection]:
    """One short-lived connection. Commits on success, rolls back on error."""
```

- `url` defaults to `get_settings().database_url`.
- Open with `psycopg.connect(url, row_factory=dict_row)` inside a `with`, and yield it.

### `src/migrate.py`

- `MIGRATIONS_DIR = PROJECT_ROOT / "db" / "migrations"`.
- `migration_files() -> list[Path]`: files matching `[0-9][0-9][0-9][0-9]_*.sql`, sorted. Two files with the same four digits raise `ValueError`.
- `applied_versions() -> set[str]`: creates `schema_migrations (version TEXT PRIMARY KEY, name TEXT NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())` if missing, then returns the versions in it.
- `migrate(verbose: bool = False) -> list[str]`: applies each pending file in order. Each file runs in its own transaction together with its row in `schema_migrations`. Returns the names applied.
- `main()`: `uv run python -m src.migrate` applies pending files and prints each name, or `Database is up to date.` With `--status` it prints `applied` or `PENDING` beside each file and changes nothing.

### `tests/conftest.py`

A fixture named `db`:

1. Read the server address from `TEST_DATABASE_URL` (default `postgresql:///postgres`).
2. Make a name `job_scraper_test_<12 random hex characters>`. Assert it starts with `job_scraper_test_`.
3. Connect to the server with `autocommit=True` and run `CREATE DATABASE "<name>"`.
4. Build the new database's address with `psycopg.conninfo.make_conninfo(server, dbname=name)`.
5. `monkeypatch.setenv("DATABASE_URL", address)`, call `reset_settings_cache()`, then `migrate()`.
6. Yield the address.
7. Afterwards call `reset_settings_cache()` and run `DROP DATABASE "<name>" WITH (FORCE)`.

The fixture never opens `DATABASE_URL` from the developer's `.env`.

## Tests

- `migrate()` with two temporary migration files applies both in order and returns both names. Point `MIGRATIONS_DIR` at a `tmp_path` with `monkeypatch.setattr`. Number the temporary files `9001_` and `9002_`, and make them create tables named `tmp_one` and `tmp_two`. The `db` fixture has already applied the real migrations, so low numbers would be skipped as soon as `0001_core.sql` exists.
- A second `migrate()` returns an empty list.
- A migration with broken SQL raises, and leaves no row in `schema_migrations` for it.
- Two files with the same number raise `ValueError`.
- `connection()` rolls back when the block raises: insert a row, raise, and check the row is gone.

## Done when

- [x] `uv run pytest tests/test_migrate.py` passes against a local PostgreSQL
- [x] `uv run python -m src.migrate --status` runs
- [x] `uv run ruff check src tests` reports no problems
- [x] After the tests, no database named `job_scraper_test_*` is left on the server

## Not in this ticket

- Any real table. T-004 adds them
- An ORM, a connection pool, or a query builder. They are not allowed in this project
