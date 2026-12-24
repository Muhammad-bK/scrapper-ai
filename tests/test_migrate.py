from pathlib import Path

import psycopg
import pytest

from src import migrate as migrate_module
from src.config import get_settings
from src.db import connection
from src.migrate import applied_versions, migrate, migration_files


def _table_exists(name: str) -> bool:
    with connection() as conn:
        row = conn.execute("SELECT to_regclass(%s) AS found", (name,)).fetchone()
    return row["found"] is not None


def test_db_fixture_uses_its_own_test_database(db: str) -> None:
    assert get_settings().database_url == db
    with connection() as conn:
        row = conn.execute("SELECT current_database() AS name").fetchone()
    assert row["name"].startswith("job_scraper_test_")


def test_migrate_applies_files_in_order(db: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(migrate_module, "MIGRATIONS_DIR", tmp_path)
    (tmp_path / "9002_two.sql").write_text("CREATE TABLE tmp_two (one_id INT REFERENCES tmp_one (id));\n")
    (tmp_path / "9001_one.sql").write_text("CREATE TABLE tmp_one (id INT PRIMARY KEY);\n")
    (tmp_path / "notes.txt").write_text("not a migration")

    assert migrate() == ["9001_one.sql", "9002_two.sql"]
    assert _table_exists("tmp_one")
    assert _table_exists("tmp_two")
    assert {"9001", "9002"} <= applied_versions()


def test_second_migrate_applies_nothing(db: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(migrate_module, "MIGRATIONS_DIR", tmp_path)
    (tmp_path / "9001_one.sql").write_text("CREATE TABLE tmp_one (id INT PRIMARY KEY);\n")

    assert migrate() == ["9001_one.sql"]
    assert migrate() == []


def test_broken_migration_raises_and_is_not_recorded(
    db: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(migrate_module, "MIGRATIONS_DIR", tmp_path)
    (tmp_path / "9001_one.sql").write_text("CREATE TABLE tmp_one (id INT PRIMARY KEY);\n")
    (tmp_path / "9002_broken.sql").write_text("CREATE TABLE tmp_two (id INT);\nCREATE TABLE (;\n")

    with pytest.raises(psycopg.Error):
        migrate()

    assert "9001" in applied_versions()
    assert "9002" not in applied_versions()
    assert not _table_exists("tmp_two")


def test_two_files_with_the_same_number_raise(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(migrate_module, "MIGRATIONS_DIR", tmp_path)
    (tmp_path / "9001_one.sql").write_text("SELECT 1;\n")
    (tmp_path / "9001_other.sql").write_text("SELECT 2;\n")

    with pytest.raises(ValueError, match="9001"):
        migration_files()


def test_migration_files_are_sorted_and_filtered(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(migrate_module, "MIGRATIONS_DIR", tmp_path)
    for name in ["0002_b.sql", "0001_a.sql", "001_short.sql", "0003_c.txt", ".gitkeep"]:
        (tmp_path / name).write_text("SELECT 1;\n")

    assert [path.name for path in migration_files()] == ["0001_a.sql", "0002_b.sql"]


def test_connection_rolls_back_on_error(db: str) -> None:
    with connection() as conn:
        conn.execute("CREATE TABLE tmp_rollback (id INT PRIMARY KEY)")

    with pytest.raises(RuntimeError, match="stop"):
        with connection() as conn:
            conn.execute("INSERT INTO tmp_rollback (id) VALUES (1)")
            raise RuntimeError("stop")

    with connection() as conn:
        row = conn.execute("SELECT count(*) AS n FROM tmp_rollback").fetchone()
    assert row["n"] == 0


def test_connection_commits_on_success(db: str) -> None:
    with connection() as conn:
        conn.execute("CREATE TABLE tmp_commit (id INT PRIMARY KEY)")
        conn.execute("INSERT INTO tmp_commit (id) VALUES (1)")

    with connection() as conn:
        row = conn.execute("SELECT count(*) AS n FROM tmp_commit").fetchone()
    assert row["n"] == 1


def test_status_prints_each_file_and_changes_nothing(
    db: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(migrate_module, "MIGRATIONS_DIR", tmp_path)
    (tmp_path / "9001_one.sql").write_text("CREATE TABLE tmp_one (id INT PRIMARY KEY);\n")
    migrate()
    (tmp_path / "9002_two.sql").write_text("CREATE TABLE tmp_two (id INT PRIMARY KEY);\n")

    migrate_module.main(["--status"])

    out = capsys.readouterr().out
    assert "applied  9001_one.sql" in out
    assert "PENDING  9002_two.sql" in out
    assert "9002" not in applied_versions()


def test_status_on_an_empty_database_creates_nothing(db: str, capsys: pytest.CaptureFixture[str]) -> None:
    with connection() as conn:
        conn.execute("DROP TABLE schema_migrations")

    migrate_module.main(["--status"])

    assert not _table_exists("schema_migrations")


def test_main_says_up_to_date(
    db: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(migrate_module, "MIGRATIONS_DIR", tmp_path)
    (tmp_path / "9001_one.sql").write_text("CREATE TABLE tmp_one (id INT PRIMARY KEY);\n")

    migrate_module.main([])
    assert capsys.readouterr().out == "9001_one.sql\n"
    migrate_module.main([])
    assert capsys.readouterr().out == "Database is up to date.\n"
