"""The one way to open a database connection (SDD 4). SQL is written by hand with psycopg."""

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row

from src.config import get_settings


@contextmanager
def connection(url: str | None = None) -> Iterator[psycopg.Connection]:
    """One short-lived connection. Commits on success, rolls back on error."""
    if url is None:
        url = get_settings().database_url
    with psycopg.connect(url, row_factory=dict_row) as conn:
        yield conn
