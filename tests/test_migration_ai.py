"""Migration 0002: the AI tables (SDD 4.5)."""

import re
from enum import StrEnum

import psycopg
import pytest
from psycopg import errors

from src.config import PROJECT_ROOT
from src.db import connection
from src.migrate import migrate
from src.models import AiCallStatus, AttemptKind, AttemptState
from tests import test_word_lists


def _add_site(conn: psycopg.Connection) -> int:
    row = conn.execute(
        "INSERT INTO sites (url, name, allowed_hosts) VALUES (%s, %s, %s) RETURNING id",
        ("https://careers.example.test/jobs", "Example Careers", ["careers.example.test"]),
    ).fetchone()
    return row["id"]


def _add_recipe(conn: psycopg.Connection, site_id: int) -> int:
    row = conn.execute(
        "INSERT INTO recipes (site_id, version, origin, body) VALUES (%s, 1, 'ai', '{}') RETURNING id",
        (site_id,),
    ).fetchone()
    return row["id"]


def _add_attempt(
    conn: psycopg.Connection,
    site_id: int,
    kind: str = "setup",
    state: str = "running",
    recipe_id: int | None = None,
) -> int:
    row = conn.execute(
        "INSERT INTO ai_attempts (site_id, kind, state, max_cost_usd, requested_by, recipe_id)"
        " VALUES (%s, %s, %s, 1, 'owner_1', %s) RETURNING id",
        (site_id, kind, state, recipe_id),
    ).fetchone()
    return row["id"]


def _add_call(conn: psycopg.Connection, site_id: int, attempt_id: int, status: str = "reserved") -> None:
    conn.execute(
        "INSERT INTO ai_calls (attempt_id, site_id, purpose, provider, model, reserved_usd, status)"
        " VALUES (%s, %s, 'invented purpose', 'fake', 'fake-model', 0.01, %s)",
        (attempt_id, site_id, status),
    )


def test_sql_file_matches_the_design() -> None:
    sdd = (PROJECT_ROOT / "docs" / "SDD.md").read_text(encoding="utf-8")
    section = sdd.split("### 4.5 Migration 0002", 1)[1].split("## 5.", 1)[0]
    block = re.search(r"```sql\n(.*?)```", section, re.DOTALL)
    assert block is not None
    sql_file = (PROJECT_ROOT / "db" / "migrations" / "0002_ai.sql").read_text(encoding="utf-8")
    body = "\n".join(line for line in sql_file.splitlines() if not line.startswith("--")).strip()
    assert body == block.group(1).strip()


def test_ai_tables_exist_after_migrate(db: str) -> None:
    assert migrate() == []  # the fixture has already applied every file
    with connection() as conn:
        for table in ["ai_attempts", "ai_calls"]:
            row = conn.execute("SELECT to_regclass(%s) AS found", (table,)).fetchone()
            assert row["found"] is not None, table


@pytest.mark.parametrize(("column", "value"), [("kind", "other"), ("state", "other")])
def test_attempt_word_outside_the_list_fails(db: str, column: str, value: str) -> None:
    with connection() as conn:
        site_id = _add_site(conn)
    with pytest.raises(errors.CheckViolation):
        with connection() as conn:
            _add_attempt(conn, site_id, **{column: value})


def test_call_status_outside_the_list_fails(db: str) -> None:
    with connection() as conn:
        site_id = _add_site(conn)
        attempt_id = _add_attempt(conn, site_id)
    with pytest.raises(errors.CheckViolation):
        with connection() as conn:
            _add_call(conn, site_id, attempt_id, status="other")


def test_deleting_a_site_deletes_its_attempts_and_calls(db: str) -> None:
    with connection() as conn:
        site_id = _add_site(conn)
        _add_call(conn, site_id, _add_attempt(conn, site_id))

    with connection() as conn:
        conn.execute("DELETE FROM sites WHERE id = %s", (site_id,))

    with connection() as conn:
        for table in ["ai_attempts", "ai_calls"]:
            assert conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"] == 0, table


def test_deleting_a_recipe_clears_the_attempt_recipe_id(db: str) -> None:
    with connection() as conn:
        site_id = _add_site(conn)
        recipe_id = _add_recipe(conn, site_id)
        attempt_id = _add_attempt(conn, site_id, recipe_id=recipe_id)

    with connection() as conn:
        conn.execute("DELETE FROM recipes WHERE id = %s", (recipe_id,))

    with connection() as conn:
        row = conn.execute("SELECT recipe_id FROM ai_attempts WHERE id = %s", (attempt_id,)).fetchone()
    assert row == {"recipe_id": None}


@pytest.mark.parametrize(
    ("table", "column", "enum"),
    [
        ("ai_attempts", "kind", AttemptKind),
        ("ai_attempts", "state", AttemptState),
        ("ai_calls", "status", AiCallStatus),
    ],
)
def test_database_check_allows_exactly_the_enum(
    db: str, table: str, column: str, enum: type[StrEnum]
) -> None:
    test_word_lists.test_database_check_allows_exactly_the_enum(db, table, column, enum)


def test_schema_migrations_holds_two_rows(db: str) -> None:
    with connection() as conn:
        rows = conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
    assert [row["version"] for row in rows] == ["0001", "0002"]
