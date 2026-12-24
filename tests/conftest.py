"""Shared test fixtures (SDD 18)."""

import re
import secrets
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from src.config import get_settings, reset_settings_cache
from src.migrate import migrate

TEST_DB_PREFIX = "job_scraper_test_"
_TEST_DB_NAME = re.compile(r"job_scraper_test_[0-9a-f]{12}")


def _checked_name(name: str) -> str:
    # Only a throwaway test database may ever be created or dropped here.
    assert name.startswith(TEST_DB_PREFIX), name
    assert _TEST_DB_NAME.fullmatch(name), name
    return name


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """A new, migrated database of its own for one test. Yields its address and drops it afterwards."""
    reset_settings_cache()
    server = get_settings().test_database_url
    name = _checked_name(TEST_DB_PREFIX + secrets.token_hex(6))
    with psycopg.connect(server, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        address = make_conninfo(server, dbname=name)
        monkeypatch.setenv("DATABASE_URL", address)
        reset_settings_cache()
        migrate()
        yield address
    finally:
        reset_settings_cache()
        with psycopg.connect(server, autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(_checked_name(name)))
            )
