"""Status of the watched sites and health of the service (tickets T-604 and T-607, SDD 15; OPS-3, OPS-5,
REL-2).

A site's status is about the site, which its watchers share, except `watch`: that is the caller's own
watch only. Nothing says who else watches the site, how many do, or what they asked for.
`full_health` gives totals only: no owner, no site name, no address.
"""

from datetime import UTC, datetime, timedelta

import psycopg

from src.budget import month_totals
from src.config import get_settings
from src.db import connection
from src.logsafe import get_logger, scrub
from src.models import RecipeState, RunKind, SiteState, TaskState, VacancyStatus
from src.scheduler import HEARTBEAT_KEY
from src.sites import get_site, stop_all_is_set, suggest_pause

VERSION = "0.1.0"
HEARTBEAT_MAX_AGE_SECONDS = 120
QUEUE_MAX_WAIT_SECONDS = 3600

_SCHEDULED_STATES = (SiteState.ACTIVE, SiteState.NEEDS_ATTENTION)

log = get_logger("status")


def is_overdue(site: dict, now: datetime) -> bool:
    """True when a scheduled site's next run is more than one interval in the past (REL-2)."""
    if site["state"] not in _SCHEDULED_STATES or site["stopped"] or site["next_run_at"] is None:
        return False
    return now - site["next_run_at"] > timedelta(seconds=site["interval_seconds"])


def site_status(site_id: int, owner_id: str, now: datetime | None = None) -> dict | None:
    """One site in the shape of `SiteStatusOut`, or None when the owner has no watch on it."""
    now = now or datetime.now(UTC)
    with connection() as conn:
        watch = conn.execute(
            "SELECT * FROM watches WHERE site_id = %s AND owner_id = %s", (site_id, owner_id)
        ).fetchone()
        if watch is None:
            return None
        last_run = conn.execute(
            "SELECT * FROM runs WHERE site_id = %s AND kind = %s AND finished_at IS NOT NULL"
            " ORDER BY finished_at DESC, id DESC LIMIT 1",
            (site_id, RunKind.COLLECT),
        ).fetchone()
        versions = conn.execute(
            "SELECT max(version) FILTER (WHERE state = %(active)s) AS active,"
            " max(version) FILTER (WHERE state = %(proposed)s) AS pending"
            " FROM recipes WHERE site_id = %(site)s",
            {"active": RecipeState.ACTIVE, "proposed": RecipeState.PROPOSED, "site": site_id},
        ).fetchone()
        open_vacancies = conn.execute(
            "SELECT count(*) AS total FROM vacancies WHERE site_id = %s AND status = %s",
            (site_id, VacancyStatus.OPEN),
        ).fetchone()["total"]
    site = get_site(site_id)
    # The service-wide switch holds every collection back on purpose, so nothing is overdue under it.
    held = site["stopped"] or stop_all_is_set()
    return {
        "site_id": site_id,
        "name": site["name"],
        "url": site["url"],
        "state": site["state"],
        "state_reason": site["state_reason"],
        "stopped": site["stopped"],
        "interval_seconds": site["interval_seconds"],
        "next_run_at": site["next_run_at"],
        "overdue": is_overdue({**site, "stopped": held}, now),
        "last_success_at": site["last_success_at"],
        "consecutive_failures": site["consecutive_failures"],
        "last_run": None if last_run is None else {**last_run, "run_id": last_run["id"]},
        "active_recipe_version": versions["active"],
        "pending_recipe_version": versions["pending"],
        "open_vacancies": open_vacancies,
        "ai_spent_month_usd": month_totals(site_id)["spent_usd"],
        "watch": {
            "watch_id": watch["id"],
            "status": watch["status"],
            "criteria": watch["criteria"],
            "interval_seconds": watch["interval_seconds"],
            "last_match_at": watch["last_match_at"],
            "suggest_pause": suggest_pause(watch, now),
        },
    }


def owner_sites(owner_id: str, now: datetime | None = None) -> list[dict]:
    """The status of every site the owner watches, ordered by name. A paused watch counts too."""
    now = now or datetime.now(UTC)
    with connection() as conn:
        rows = conn.execute(
            "SELECT s.id FROM sites s JOIN watches w ON w.site_id = s.id"
            " WHERE w.owner_id = %s ORDER BY s.name, s.id",
            (owner_id,),
        ).fetchall()
    statuses = (site_status(row["id"], owner_id, now) for row in rows)
    return [status for status in statuses if status is not None]  # a watch removed in between


def site_runs(site_id: int, limit: int) -> list[dict]:
    """The site's latest runs of any kind, newest first. The caller checks who may read them."""
    with connection() as conn:
        return conn.execute(
            "SELECT * FROM runs WHERE site_id = %s ORDER BY started_at DESC, id DESC LIMIT %s",
            (site_id, limit),
        ).fetchall()


def full_health(now: datetime | None = None) -> dict:
    """Whether the database, the scheduler and the queue work, in the shape of `HealthOut` (OPS-5).

    A database that cannot be reached is an answer (`down`), not an error.
    """
    now = now or datetime.now(UTC)
    try:
        return _read_health(now)
    except psycopg.OperationalError as error:
        log.error("health call cannot reach the database: %s", scrub(str(error)))
        return {
            "status": "down",
            "problems": ["The database cannot be reached."],
            "database": False,
            "migrations": 0,
            "worker_enabled": False,
            "heartbeat_age_seconds": None,
            "queued_tasks": 0,
            "running_tasks": 0,
            "oldest_queued_seconds": None,
            "stop_all": False,
            "sites_needing_attention": 0,
            "sites_overdue": 0,
            "version": "",
        }


def _seconds_since(then: datetime, now: datetime) -> int:
    return max(0, int((now - then).total_seconds()))


def _read_health(now: datetime) -> dict:
    with connection() as conn:
        migrations = conn.execute("SELECT count(*) AS total FROM schema_migrations").fetchone()["total"]
        heartbeat = conn.execute(
            "SELECT value FROM service_state WHERE key = %s", (HEARTBEAT_KEY,)
        ).fetchone()
        tasks = conn.execute(
            "SELECT count(*) FILTER (WHERE state = %(queued)s) AS queued,"
            " count(*) FILTER (WHERE state = %(running)s) AS running,"
            " min(created_at) FILTER (WHERE state = %(queued)s) AS oldest"
            " FROM tasks WHERE state IN (%(queued)s, %(running)s)",
            {"queued": TaskState.QUEUED, "running": TaskState.RUNNING},
        ).fetchone()
        sites = conn.execute("SELECT state, stopped, next_run_at, interval_seconds FROM sites").fetchall()
    worker_enabled = get_settings().scraper_run_worker
    stop_all = stop_all_is_set()
    age = None if heartbeat is None else _seconds_since(datetime.fromisoformat(heartbeat["value"]), now)
    oldest = None if tasks["oldest"] is None else _seconds_since(tasks["oldest"], now)
    overdue = sum(is_overdue(site, now) for site in sites)

    problems = []
    if worker_enabled and age is None:
        problems.append("The scheduler has never reported.")
    elif worker_enabled and age > HEARTBEAT_MAX_AGE_SECONDS:
        problems.append(f"The scheduler has not reported for {age // 60} minutes.")
    # The service-wide switch holds work back on purpose, so waiting and late work are not problems then.
    if not stop_all:
        if oldest is not None and oldest > QUEUE_MAX_WAIT_SECONDS:
            problems.append(f"The oldest queued task has waited {oldest // 60} minutes.")
        if overdue:
            problems.append("1 site is overdue." if overdue == 1 else f"{overdue} sites are overdue.")

    return {
        "status": "degraded" if problems else "ok",
        "problems": problems,
        "database": True,
        "migrations": migrations,
        "worker_enabled": worker_enabled,
        "heartbeat_age_seconds": age,
        "queued_tasks": tasks["queued"],
        "running_tasks": tasks["running"],
        "oldest_queued_seconds": oldest,
        "stop_all": stop_all,
        "sites_needing_attention": sum(site["state"] == SiteState.NEEDS_ATTENTION for site in sites),
        "sites_overdue": overdue,
        "version": VERSION,
    }
