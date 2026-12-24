"""Sites and watches (SDD 4.1, 9.1, 10).

A watch knows its owner only as an opaque id chosen by Job Engine, plus the criteria that owner shared.
"Not yours" and "not there" give the same answer. A watch of any status lets its owner act on the site.
"""

import re
from datetime import datetime
from urllib.parse import urlsplit

import psycopg
from psycopg.types.json import Jsonb

from src.db import connection
from src.identity import normalize_site_url
from src.models import Criteria, Outcome, Reason, SiteState, WatchStatus

_OWNER_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
FAILURE_LIMIT = 3  # failed runs in a row before a site needs attention (COL-8)
_FAILED_OUTCOMES = (Outcome.TOTAL_FAILURE, Outcome.AUTHENTICATION_ERROR)


def _check_owner_id(owner_id: str) -> None:
    if not isinstance(owner_id, str) or not _OWNER_ID.fullmatch(owner_id):
        raise ValueError("owner_id must be 1 to 64 letters, digits, '_' or '-'")


def create_site(url: str, name: str, allowed_hosts: list[str]) -> int:
    """Store a new site under its normalised URL and return its id. The URL's own host is always allowed."""
    normalized = normalize_site_url(url)
    url_host = urlsplit(normalized).hostname
    if not url_host:
        raise ValueError("site URL must name a host")
    hosts: list[str] = []
    for host in [*allowed_hosts, url_host]:
        host = host.strip().lower()
        if host and host not in hosts:
            hosts.append(host)
    try:
        with connection() as conn:
            row = conn.execute(
                "INSERT INTO sites (url, name, allowed_hosts) VALUES (%s, %s, %s) RETURNING id",
                (normalized, name, hosts),
            ).fetchone()
    except psycopg.errors.UniqueViolation as exc:
        raise ValueError("site already exists") from exc
    return row["id"]


def get_site(site_id: int) -> dict | None:
    with connection() as conn:
        return conn.execute("SELECT * FROM sites WHERE id = %s", (site_id,)).fetchone()


def find_site_by_url(url: str) -> dict | None:
    with connection() as conn:
        return conn.execute("SELECT * FROM sites WHERE url = %s", (normalize_site_url(url),)).fetchone()


def set_site_state(site_id: int, state: SiteState, reason: str | None = None) -> None:
    """Change a site's state and reason. A site that does not exist raises ValueError."""
    with connection() as conn:
        cursor = conn.execute(
            "UPDATE sites SET state = %s, state_reason = %s, updated_at = now() WHERE id = %s",
            (SiteState(state), reason, site_id),
        )
        if cursor.rowcount == 0:
            raise ValueError("site not found")


def record_site_result(
    site_id: int, run_id: int, outcome: Outcome, reason: Reason, finished_at: datetime
) -> dict:
    """Count a finished run into the site's failure streak and return the site row (SDD 13.3).

    Three failed runs in a row turn an active site into one that needs attention, and one good run turns it
    back. A skipped run, or one stopped by the kill switch, changes nothing.
    """
    with connection() as conn:
        site = conn.execute("SELECT * FROM sites WHERE id = %s FOR UPDATE", (site_id,)).fetchone()
        if site is None:
            raise ValueError("site not found")
        if outcome == Outcome.SKIPPED or reason == Reason.KILL_SWITCH:
            return site
        state, state_reason = site["state"], site["state_reason"]
        if outcome in _FAILED_OUTCOMES:
            failures = site["consecutive_failures"] + 1
            if failures >= FAILURE_LIMIT and state == SiteState.ACTIVE:
                state = SiteState.NEEDS_ATTENTION
                state_reason = (
                    f"Three collections in a row failed ({Reason(reason)}). The site is retried once a day."
                )
        else:
            failures = 0
            if state == SiteState.NEEDS_ATTENTION:
                state, state_reason = SiteState.ACTIVE, None
        return conn.execute(
            "UPDATE sites SET consecutive_failures = %s, state = %s, state_reason = %s, updated_at = now()"
            " WHERE id = %s RETURNING *",
            (failures, state, state_reason, site_id),
        ).fetchone()


def create_watch(site_id: int, owner_id: str, criteria: Criteria) -> int:
    """Store one owner's watch on a site and return its id. One watch per site and owner."""
    _check_owner_id(owner_id)
    try:
        with connection() as conn:
            row = conn.execute(
                "INSERT INTO watches (site_id, owner_id, criteria) VALUES (%s, %s, %s) RETURNING id",
                (site_id, owner_id, Jsonb(criteria.model_dump())),
            ).fetchone()
    except psycopg.errors.UniqueViolation as exc:
        raise ValueError("watch already exists") from exc
    return row["id"]


def get_watch(watch_id: int) -> dict | None:
    with connection() as conn:
        return conn.execute("SELECT * FROM watches WHERE id = %s", (watch_id,)).fetchone()


def get_watch_for_owner(watch_id: int, owner_id: str) -> dict | None:
    """The watch if it belongs to this owner. None when it is missing or someone else's: the same answer."""
    with connection() as conn:
        return conn.execute(
            "SELECT * FROM watches WHERE id = %s AND owner_id = %s", (watch_id, owner_id)
        ).fetchone()


def active_watches(site_id: int) -> list[dict]:
    """The site's active watches, each with its criteria as a Criteria object."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM watches WHERE site_id = %s AND status = %s ORDER BY id",
            (site_id, WatchStatus.ACTIVE),
        ).fetchall()
    return [{**row, "criteria": Criteria.model_validate(row["criteria"])} for row in rows]


def owner_watches_site(site_id: int, owner_id: str) -> bool:
    """True when the owner has a watch on the site, whatever its status (a paused one counts too)."""
    with connection() as conn:
        row = conn.execute(
            "SELECT EXISTS (SELECT 1 FROM watches WHERE site_id = %s AND owner_id = %s) AS found",
            (site_id, owner_id),
        ).fetchone()
    return row["found"]


def is_stopped(site_id: int) -> bool:
    """True when the site's own switch or the service-wide stop_all switch is on."""
    with connection() as conn:
        row = conn.execute(
            """
            SELECT COALESCE((SELECT stopped FROM sites WHERE id = %s), false)
                OR COALESCE((SELECT value = 'true'::jsonb FROM service_state WHERE key = 'stop_all'), false)
                AS stopped
            """,
            (site_id,),
        ).fetchone()
    return row["stopped"]
