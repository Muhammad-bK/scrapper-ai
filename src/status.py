"""The health of each watched site, as Job Engine shows it to a user (ticket T-604, SDD 15; OPS-3, REL-2).

Everything here is about the site, which its watchers share, except `watch`: that is the caller's own
watch only. Nothing says who else watches the site, how many do, or what they asked for.
"""

from datetime import UTC, datetime, timedelta

from src.budget import month_totals
from src.db import connection
from src.models import RecipeState, RunKind, SiteState, VacancyStatus
from src.sites import get_site, stop_all_is_set, suggest_pause

_SCHEDULED_STATES = (SiteState.ACTIVE, SiteState.NEEDS_ATTENTION)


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
