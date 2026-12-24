"""The scheduler: queues a collection for every due site, and retention once a day (SDD 11.3, 13.4).

It only adds tasks to the queue. It never fetches, and it must never import ``src.llm``, directly or
through another module (AGENTS.md 6, REL-1). The worker runs it in its own thread (`src/worker.py`).
"""

import threading
from datetime import UTC, datetime, timedelta

from psycopg.types.json import Jsonb

from src.config import get_settings
from src.db import connection
from src.logsafe import get_logger, scrub
from src.models import SiteState, TaskKind, WatchStatus
from src.retention import retention_due
from src.tasks import enqueue

MIN_INTERVAL_SECONDS = 3_600  # one hour (COL-6)
MAX_INTERVAL_SECONDS = 604_800  # seven days (COL-6)
NEEDS_ATTENTION_DELAY = timedelta(hours=24)  # a site that needs attention is retried daily (D6.9)
HEARTBEAT_KEY = "worker_heartbeat"
RETENTION_LOCK = 724400

log = get_logger("scheduler")


def site_interval(site_id: int) -> int:
    """The shortest interval among the site's active watches that set one, else the default; 1 h to 7 days."""
    with connection() as conn:
        row = conn.execute(
            "SELECT min(interval_seconds) AS shortest FROM watches WHERE site_id = %s AND status = %s",
            (site_id, WatchStatus.ACTIVE),
        ).fetchone()
    seconds = row["shortest"]
    if seconds is None:
        seconds = get_settings().scraper_default_interval_seconds
    return max(MIN_INTERVAL_SECONDS, min(MAX_INTERVAL_SECONDS, seconds))


def schedule_next(site_id: int, finished_at: datetime) -> datetime:
    """Store the site's interval and its next run time, and return that time.

    The next run is the finish time plus the interval, or plus 24 hours for a site that needs attention.
    """
    interval = site_interval(site_id)
    with connection() as conn:
        row = conn.execute(
            """
            UPDATE sites
               SET interval_seconds = %(interval)s,
                   next_run_at = %(finished)s + CASE WHEN state = %(attention)s
                                                    THEN make_interval(secs => %(attention_secs)s)
                                                    ELSE make_interval(secs => %(interval)s) END,
                   updated_at = now()
             WHERE id = %(site)s
            RETURNING next_run_at
            """,
            {
                "interval": interval,
                "finished": finished_at,
                "attention": SiteState.NEEDS_ATTENTION,
                "attention_secs": int(NEEDS_ATTENTION_DELAY.total_seconds()),
                "site": site_id,
            },
        ).fetchone()
    if row is None:
        raise ValueError("site not found")
    return row["next_run_at"]


def due_sites(now: datetime) -> list[int]:
    """Ids of the sites a collection should be queued for at `now`, the longest-waiting first."""
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT s.id FROM sites s
             WHERE s.state IN (%(active)s, %(attention)s)
               AND NOT s.stopped
               AND NOT COALESCE((SELECT value = 'true'::jsonb FROM service_state WHERE key = 'stop_all'),
                                false)
               AND EXISTS (SELECT 1 FROM watches w WHERE w.site_id = s.id AND w.status = %(watch)s)
               AND EXISTS (SELECT 1 FROM recipes r WHERE r.site_id = s.id AND r.state = 'active')
               AND (s.next_run_at IS NULL OR s.next_run_at <= %(now)s)
               AND NOT EXISTS (SELECT 1 FROM tasks t
                                WHERE t.site_id = s.id AND t.kind = %(collect)s
                                  AND t.state IN ('queued', 'running'))
             ORDER BY s.next_run_at NULLS FIRST, s.id
            """,
            {
                "active": SiteState.ACTIVE,
                "attention": SiteState.NEEDS_ATTENTION,
                "watch": WatchStatus.ACTIVE,
                "now": now,
                "collect": TaskKind.COLLECT,
            },
        ).fetchall()
    return [row["id"] for row in rows]


def write_heartbeat(now: datetime) -> None:
    """Store `now` as an ISO string under `worker_heartbeat` in `service_state`."""
    with connection() as conn:
        conn.execute(
            "INSERT INTO service_state (key, value) VALUES (%s, %s)"
            " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            (HEARTBEAT_KEY, Jsonb(now.isoformat())),
        )


def queue_retention(now: datetime) -> None:
    """Queue the daily retention task, unless one is open or was already created on `now`'s UTC day.

    The unique index on open tasks does not cover a task without a site (NULLs are distinct), so the
    check is made here, under an advisory lock that keeps two schedulers from both passing it.
    """
    with connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (RETENTION_LOCK,))
        is_open = conn.execute(
            "SELECT 1 FROM tasks WHERE kind = %s AND state IN ('queued', 'running') LIMIT 1",
            (TaskKind.RETENTION,),
        ).fetchone()
        if is_open is None and retention_due(now):
            enqueue(TaskKind.RETENTION, None)  # commits on its own connection while the lock is held


def tick(now: datetime | None = None) -> int:
    """Write the heartbeat, queue a collection for each due site, then the daily retention task.

    Return how many collections were queued.
    """
    if now is None:
        now = datetime.now(UTC)
    write_heartbeat(now)
    queued = 0
    for site_id in due_sites(now):
        # None means another claimer queued one in the meantime; the unique index keeps it to one.
        if enqueue(TaskKind.COLLECT, site_id) is not None:
            queued += 1
    queue_retention(now)
    return queued


def run_scheduler(stop: threading.Event, every_seconds: float = 30.0) -> None:
    """Call `tick` until the stop event is set, waiting `every_seconds` between calls."""
    while not stop.is_set():
        try:
            tick()
        except Exception as error:  # the ticket's rule: a failing tick is logged and the loop goes on
            log.error("scheduler tick failed: %s", scrub(str(error)))
        stop.wait(every_seconds)
