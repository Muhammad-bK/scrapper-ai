"""Migration 0001: the core tables (SDD 4.4)."""

import re

import psycopg
import pytest
from psycopg import errors

from src.config import PROJECT_ROOT
from src.db import connection

CORE_TABLES = [
    "sites",
    "watches",
    "recipes",
    "runs",
    "vacancies",
    "tasks",
    "recorded_pages",
    "fetch_counters",
    "robots_cache",
    "service_state",
]


def _add_site(conn: psycopg.Connection, url: str = "https://careers.example.test/jobs") -> int:
    row = conn.execute(
        "INSERT INTO sites (url, name, allowed_hosts) VALUES (%s, %s, %s) RETURNING id",
        (url, "Example Careers", ["careers.example.test"]),
    ).fetchone()
    return row["id"]


def _add_recipe(conn: psycopg.Connection, site_id: int, version: int, state: str = "proposed") -> int:
    row = conn.execute(
        "INSERT INTO recipes (site_id, version, state, origin, body)"
        " VALUES (%s, %s, %s, 'hand', '{}') RETURNING id",
        (site_id, version, state),
    ).fetchone()
    return row["id"]


def _add_task(conn: psycopg.Connection, site_id: int, kind: str = "collect", state: str = "queued") -> None:
    conn.execute("INSERT INTO tasks (kind, site_id, state) VALUES (%s, %s, %s)", (kind, site_id, state))


def test_sql_file_matches_the_design() -> None:
    sdd = (PROJECT_ROOT / "docs" / "SDD.md").read_text(encoding="utf-8")
    section = sdd.split("### 4.4 Migration 0001", 1)[1].split("### 4.5", 1)[0]
    block = re.search(r"```sql\n(.*?)```", section, re.DOTALL)
    assert block is not None
    sql_file = (PROJECT_ROOT / "db" / "migrations" / "0001_core.sql").read_text(encoding="utf-8")
    body = "\n".join(line for line in sql_file.splitlines() if not line.startswith("--")).strip()
    assert body == block.group(1).strip()


def test_core_tables_exist(db: str) -> None:
    with connection() as conn:
        for table in CORE_TABLES:
            row = conn.execute("SELECT to_regclass(%s) AS found", (table,)).fetchone()
            assert row["found"] is not None, table


def test_ai_tables_are_not_in_this_migration(db: str) -> None:
    first = (PROJECT_ROOT / "db" / "migrations" / "0001_core.sql").read_text(encoding="utf-8")
    with connection() as conn:
        # The fixture applies every migration, so empty the throwaway database and apply 0001 alone.
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
        conn.execute(first)
        assert conn.execute("SELECT to_regclass('sites') AS found").fetchone()["found"] is not None
        for table in ["ai_attempts", "ai_calls"]:
            row = conn.execute("SELECT to_regclass(%s) AS found", (table,)).fetchone()
            assert row["found"] is None, table


def test_vacancy_change_seq_exists(db: str) -> None:
    with connection() as conn:
        row = conn.execute("SELECT to_regclass('vacancy_change_seq') AS found").fetchone()
        assert row["found"] is not None
        assert conn.execute("SELECT nextval('vacancy_change_seq') AS n").fetchone()["n"] == 1


def test_service_state_starts_with_stop_all_false(db: str) -> None:
    with connection() as conn:
        rows = conn.execute("SELECT key, value FROM service_state").fetchall()
    assert rows == [{"key": "stop_all", "value": False}]


def test_site_state_outside_the_list_fails(db: str) -> None:
    with pytest.raises(errors.CheckViolation):
        with connection() as conn:
            conn.execute(
                "INSERT INTO sites (url, name, allowed_hosts, state) VALUES (%s, %s, %s, 'broken')",
                ("https://careers.example.test/jobs", "Example Careers", ["careers.example.test"]),
            )


def test_owner_id_with_a_space_fails(db: str) -> None:
    with connection() as conn:
        site_id = _add_site(conn)
    with pytest.raises(errors.CheckViolation):
        with connection() as conn:
            conn.execute("INSERT INTO watches (site_id, owner_id) VALUES (%s, 'a b')", (site_id,))


def test_two_active_recipes_for_one_site_fail(db: str) -> None:
    with connection() as conn:
        site_id = _add_site(conn)
        _add_recipe(conn, site_id, 1, state="active")
    with pytest.raises(errors.UniqueViolation):
        with connection() as conn:
            _add_recipe(conn, site_id, 2, state="active")


def test_one_open_task_per_site_and_kind(db: str) -> None:
    with connection() as conn:
        site_id = _add_site(conn)
        _add_task(conn, site_id)
    with pytest.raises(errors.UniqueViolation):
        with connection() as conn:
            _add_task(conn, site_id)
    with connection() as conn:
        _add_task(conn, site_id, state="done")
        count = conn.execute("SELECT count(*) AS n FROM tasks WHERE site_id = %s", (site_id,)).fetchone()["n"]
    assert count == 2


def test_deleting_a_site_deletes_what_belongs_to_it(db: str) -> None:
    with connection() as conn:
        site_id = _add_site(conn)
        other_id = _add_site(conn, "https://jobs.example.test/")
        conn.execute("INSERT INTO watches (site_id, owner_id) VALUES (%s, 'owner_1')", (site_id,))
        recipe_id = _add_recipe(conn, site_id, 1)
        conn.execute(
            "INSERT INTO runs (site_id, recipe_id, kind) VALUES (%s, %s, 'collect')",
            (site_id, recipe_id),
        )
        conn.execute(
            """
            INSERT INTO vacancies (site_id, vacancy_key, key_strength, url, canonical_url, title, company,
                                   detail_state, first_seen, last_seen, list_fingerprint, recipe_version,
                                   change_seq)
            VALUES (%s, 'k1', 'strong', 'https://careers.example.test/jobs/1',
                    'https://careers.example.test/jobs/1', 'Invented Engineer', 'Example Co',
                    'full', now(), now(), 'fp', 1, nextval('vacancy_change_seq'))
            """,
            (site_id,),
        )
        _add_task(conn, site_id)
        conn.execute("INSERT INTO watches (site_id, owner_id) VALUES (%s, 'owner_1')", (other_id,))

    with connection() as conn:
        conn.execute("DELETE FROM sites WHERE id = %s", (site_id,))

    with connection() as conn:
        for table in ["watches", "recipes", "runs", "vacancies", "tasks"]:
            query = f"SELECT count(*) AS n FROM {table} WHERE site_id = %s"
            assert conn.execute(query, (site_id,)).fetchone()["n"] == 0, table
        kept = conn.execute("SELECT count(*) AS n FROM watches WHERE site_id = %s", (other_id,)).fetchone()
        assert kept["n"] == 1
