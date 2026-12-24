"""Applies the numbered SQL files in db/migrations/ (SDD 4, 19).

Run with `uv run python -m src.migrate`, or `uv run python -m src.migrate --status` to look only.
"""

import argparse
from pathlib import Path

from src.config import PROJECT_ROOT
from src.db import connection

MIGRATIONS_DIR = PROJECT_ROOT / "db" / "migrations"

_PATTERN = "[0-9][0-9][0-9][0-9]_*.sql"

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""


def _version(path: Path) -> str:
    return path.name[:4]


def migration_files() -> list[Path]:
    files = sorted(MIGRATIONS_DIR.glob(_PATTERN))
    seen: dict[str, Path] = {}
    for path in files:
        version = _version(path)
        if version in seen:
            raise ValueError(f"Two migrations share the number {version}: {seen[version].name}, {path.name}")
        seen[version] = path
    return files


def applied_versions() -> set[str]:
    with connection() as conn:
        conn.execute(_CREATE_TABLE)
        rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
    return {row["version"] for row in rows}


def migrate(verbose: bool = False) -> list[str]:
    files = migration_files()
    done = applied_versions()
    applied: list[str] = []
    for path in files:
        version = _version(path)
        if version in done:
            continue
        sql = path.read_text(encoding="utf-8")
        # The file and its row commit together, or neither does.
        with connection() as conn:
            conn.execute(sql)
            conn.execute(
                "INSERT INTO schema_migrations (version, name) VALUES (%s, %s)",
                (version, path.name),
            )
        applied.append(path.name)
        if verbose:
            print(path.name)
    return applied


def _recorded_versions() -> set[str]:
    # Like applied_versions(), but read-only: a missing table means nothing is applied yet.
    with connection() as conn:
        found = conn.execute("SELECT to_regclass('schema_migrations') AS t").fetchone()["t"]
        if found is None:
            return set()
        rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
    return {row["version"] for row in rows}


def _print_status() -> None:
    done = _recorded_versions()
    for path in migration_files():
        mark = "applied" if _version(path) in done else "PENDING"
        print(f"{mark:8} {path.name}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m src.migrate", description="Apply pending migrations.")
    parser.add_argument("--status", action="store_true", help="show each migration's state, change nothing")
    args = parser.parse_args(argv)
    if args.status:
        _print_status()
        return
    if not migrate(verbose=True):
        print("Database is up to date.")


if __name__ == "__main__":
    main()
