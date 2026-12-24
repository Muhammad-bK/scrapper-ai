"""Retention: how long collected data is kept (SDD 13.4, VAC-8).

It only works on the database. It must never import ``src.llm``, directly or through another module
(AGENTS.md 6).
"""

from datetime import UTC, datetime, timedelta

from src.db import connection
from src.models import TaskKind, VacancyStatus

TEXT_DAYS = 90
ROW_DAYS = 365
TASK_DAYS = 30


def apply_retention(now: datetime | None = None) -> dict:
    """Remove what is older than agreed and return how many rows each of the four steps touched.

    Each step is its own transaction. An open vacancy is never touched, and removing text takes no new
    `change_seq`: Job Engine already heard that the job closed.
    """
    if now is None:
        now = datetime.now(UTC)
    text_cutoff = now - timedelta(days=TEXT_DAYS)
    row_cutoff = now - timedelta(days=ROW_DAYS)
    task_cutoff = now - timedelta(days=TASK_DAYS)
    steps = (
        (
            "text_removed",
            """
            UPDATE vacancies
               SET description = NULL, location = NULL, employment_type = NULL, work_arrangement = NULL,
                   department = NULL, pay = NULL, language = NULL, text_removed_at = %(now)s
             WHERE status = %(closed)s AND closed_at < %(cutoff)s AND text_removed_at IS NULL
            """,
            text_cutoff,
        ),
        (
            "vacancies_deleted",
            "DELETE FROM vacancies WHERE status = %(closed)s AND closed_at < %(cutoff)s",
            row_cutoff,
        ),
        ("runs_deleted", "DELETE FROM runs WHERE started_at < %(cutoff)s", row_cutoff),
        (
            "tasks_deleted",
            "DELETE FROM tasks WHERE state IN ('done', 'failed') AND finished_at < %(cutoff)s",
            task_cutoff,
        ),
    )
    counts = {}
    for name, statement, cutoff in steps:
        with connection() as conn:
            params = {"now": now, "cutoff": cutoff, "closed": VacancyStatus.CLOSED}
            counts[name] = conn.execute(statement, params).rowcount
    return counts


def retention_due(now: datetime) -> bool:
    """True when no retention task was created on the same UTC day as `now`."""
    day_start = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    with connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM tasks WHERE kind = %s AND created_at >= %s AND created_at < %s LIMIT 1",
            (TaskKind.RETENTION, day_start, day_start + timedelta(days=1)),
        ).fetchone()
    return row is None
