"""The task queue, kept in the `tasks` table so that work survives a restart (SDD 11.1)."""

from datetime import datetime

import psycopg
from psycopg.types.json import Jsonb

from src.db import connection
from src.logsafe import scrub
from src.models import TaskKind


def enqueue(kind: TaskKind, site_id: int | None, payload: dict | None = None,
            run_after: datetime | None = None) -> int | None:
    """Add a queued task and return its id. None if the site already has an open task of this kind."""
    try:
        with connection() as conn:
            row = conn.execute(
                "INSERT INTO tasks (kind, site_id, payload, run_after)"
                " VALUES (%s, %s, %s, COALESCE(%s, now())) RETURNING id",
                (kind, site_id, Jsonb(payload or {}), run_after),
            ).fetchone()
    except psycopg.errors.UniqueViolation:
        return None
    return row["id"]


def claim(lease_seconds: int = 1800) -> dict | None:
    """Mark the oldest due task as running and return it, or None if there is none to take.

    SKIP LOCKED lets several claimers work at once without ever taking the same task.
    """
    with connection() as conn:
        return conn.execute(
            """
            UPDATE tasks
               SET state = 'running',
                   lease_until = now() + make_interval(secs => %s),
                   attempts = attempts + 1
             WHERE id = (
                    SELECT t.id FROM tasks t
                     WHERE t.state = 'queued' AND t.run_after <= now()
                       AND NOT EXISTS (SELECT 1 FROM tasks r
                                        WHERE r.site_id = t.site_id AND r.state = 'running')
                     ORDER BY t.run_after, t.id
                     FOR UPDATE SKIP LOCKED
                     LIMIT 1)
            RETURNING *
            """,
            (lease_seconds,),
        ).fetchone()


def complete(task_id: int, result: dict | None = None) -> None:
    """Mark a task as done and store its result."""
    with connection() as conn:
        conn.execute(
            "UPDATE tasks SET state = 'done', result = %s, finished_at = now(), lease_until = NULL"
            " WHERE id = %s",
            (None if result is None else Jsonb(result), task_id),
        )


def fail(task_id: int, error: str) -> None:
    """Mark a task as failed and store the error, with secrets removed."""
    with connection() as conn:
        conn.execute(
            "UPDATE tasks SET state = 'failed', error = %s, finished_at = now(), lease_until = NULL"
            " WHERE id = %s",
            (scrub(error), task_id),
        )


def release(task_id: int, delay_seconds: int) -> None:
    """Put a running task back in the queue for later. The attempt is not counted."""
    with connection() as conn:
        conn.execute(
            "UPDATE tasks SET state = 'queued', run_after = now() + make_interval(secs => %s),"
            " lease_until = NULL, attempts = attempts - 1"
            " WHERE id = %s AND state = 'running'",
            (delay_seconds, task_id),
        )


def requeue_expired(max_attempts: int = 3) -> int:
    """Queue again each running task whose lease has passed, or fail it after max_attempts.

    Return the number of tasks touched.
    """
    with connection() as conn:
        cursor = conn.execute(
            """
            UPDATE tasks
               SET state = CASE WHEN attempts < %(max)s THEN 'queued' ELSE 'failed' END,
                   error = CASE WHEN attempts < %(max)s THEN error ELSE 'lease expired' END,
                   finished_at = CASE WHEN attempts < %(max)s THEN NULL ELSE now() END,
                   lease_until = NULL
             WHERE state = 'running' AND lease_until < now()
            """,
            {"max": max_attempts},
        )
        return cursor.rowcount


def open_task(site_id: int, kind: TaskKind) -> dict | None:
    """The site's queued or running task of this kind, or None. There is at most one."""
    with connection() as conn:
        return conn.execute(
            "SELECT * FROM tasks WHERE site_id = %s AND kind = %s AND state IN ('queued', 'running')"
            " ORDER BY id LIMIT 1",
            (site_id, TaskKind(kind)),
        ).fetchone()


def get_task(task_id: int) -> dict | None:
    """Return the task row, or None."""
    with connection() as conn:
        return conn.execute("SELECT * FROM tasks WHERE id = %s", (task_id,)).fetchone()
