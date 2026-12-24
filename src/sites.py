"""Sites and watches (SDD 4.1, 9.1, 10).

A watch knows its owner only as an opaque id chosen by Job Engine, plus the criteria that owner shared.
"Not yours" and "not there" give the same answer. A watch of any status lets its owner act on the site.
"""

import re
from contextlib import nullcontext
from datetime import datetime, timedelta
from urllib.parse import urlsplit

import psycopg
from psycopg.types.json import Jsonb

from src.config import get_settings
from src.db import connection
from src.identity import normalize_site_url
from src.models import (
    Criteria,
    Outcome,
    Reason,
    RecipeState,
    RunKind,
    SiteState,
    TaskKind,
    WatchStatus,
)
from src.netguard import parse_target
from src.scheduler import MAX_INTERVAL_SECONDS, MIN_INTERVAL_SECONDS
from src.tasks import enqueue

_OWNER_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
FAILURE_LIMIT = 3  # failed runs in a row before a site needs attention (COL-8)
_FAILED_OUTCOMES = (Outcome.TOTAL_FAILURE, Outcome.AUTHENTICATION_ERROR)
_MAX_HOSTS = 10
QUIET_DAYS = 60  # an active watch with no new match for this long is suggested for pausing (COL-10)
_BAD_URL = "that URL cannot be used"
# States without a working recipe: registering such a site again is how a user tries again (SDD 12.1).
_TRY_AGAIN = (SiteState.REGISTERED, SiteState.UNSUPPORTED)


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


def record_match(watch_id: int, when: datetime) -> None:
    """Note that a pull delivered a new matching vacancy to this watch (SDD 13.6)."""
    with connection() as conn:
        conn.execute("UPDATE watches SET last_match_at = %s WHERE id = %s", (when, watch_id))


def suggest_pause(watch: dict, now: datetime) -> bool:
    """True for an active watch, at least QUIET_DAYS old, with no match in that time. Nothing is paused."""
    since = now - timedelta(days=QUIET_DAYS)
    return (
        watch["status"] == WatchStatus.ACTIVE
        and watch["created_at"] <= since
        and (watch["last_match_at"] is None or watch["last_match_at"] <= since)
    )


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


def set_site_stopped(site_id: int, stopped: bool) -> None:
    """Turn one site's kill switch on or off (SDD 13.5). A site that does not exist raises ValueError."""
    with connection() as conn:
        cursor = conn.execute(
            "UPDATE sites SET stopped = %s, updated_at = now() WHERE id = %s", (stopped, site_id)
        )
        if cursor.rowcount == 0:
            raise ValueError("site not found")


def set_stop_all(stopped: bool) -> None:
    """Turn the service-wide kill switch on or off."""
    with connection() as conn:
        conn.execute(
            "INSERT INTO service_state (key, value) VALUES ('stop_all', %s)"
            " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            (Jsonb(stopped),),
        )


def stop_all_is_set() -> bool:
    with connection() as conn:
        row = conn.execute("SELECT value FROM service_state WHERE key = 'stop_all'").fetchone()
    return row is not None and row["value"] is True


def _extra_host(host: str) -> str:
    """One extra host in its stored spelling. Anything but a plain public host name is refused."""
    host = host.lower().removesuffix(".")
    try:
        parsed = parse_target(f"https://{host}/").host
    except ValueError as exc:
        raise ValueError(_BAD_URL) from exc
    # "name/path", "name?query" and "name:443" parse too, but they are not host names.
    if parsed != host:
        raise ValueError(_BAD_URL)
    return host


def _with_extra_hosts(hosts: list[str], extra_hosts: list[str]) -> list[str]:
    merged = list(dict.fromkeys([*hosts, *(_extra_host(host) for host in extra_hosts)]))
    if len(merged) > _MAX_HOSTS:
        raise ValueError(f"a site can have at most {_MAX_HOSTS} approved hosts")
    return merged


def register_site(
    owner_id: str,
    url: str,
    name: str | None,
    criteria: Criteria,
    extra_hosts: list[str],
    interval_seconds: int | None,
) -> dict:
    """Add this owner's watch on a careers URL, creating the site when it is new (SDD 12.1, REG-5).

    The site and the watch are written in one transaction. The `assess` task is queued after it, when the
    worker can see the site. If that step is lost, registering again queues it.
    """
    _check_owner_id(owner_id)
    try:
        clean = normalize_site_url(url)
        host = parse_target(clean).host  # also refuses a host written as an address
    except ValueError as exc:
        raise ValueError(_BAD_URL) from exc

    with connection() as conn:
        site = conn.execute("SELECT * FROM sites WHERE url = %s FOR UPDATE", (clean,)).fetchone()
        already_known = site is not None
        if site is None:
            hosts = _with_extra_hosts([host], extra_hosts)
            site = conn.execute(
                "INSERT INTO sites (url, name, allowed_hosts) VALUES (%s, %s, %s)"
                " ON CONFLICT (url) DO NOTHING RETURNING *",
                (clean, (name or "").strip() or host, hosts),
            ).fetchone()
            if site is None:  # another call created it just now
                already_known = True
                site = conn.execute("SELECT * FROM sites WHERE url = %s FOR UPDATE", (clean,)).fetchone()

        watch_id = conn.execute(
            "INSERT INTO watches (site_id, owner_id, criteria, interval_seconds) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (site_id, owner_id) DO UPDATE"
            " SET criteria = EXCLUDED.criteria, interval_seconds = EXCLUDED.interval_seconds"
            " RETURNING id",
            (site["id"], owner_id, Jsonb(criteria.model_dump()), interval_seconds),
        ).fetchone()["id"]

        state, state_reason, hosts = site["state"], site["state_reason"], site["allowed_hosts"]
        assess = not already_known or state in _TRY_AGAIN
        if already_known and assess:
            state, state_reason = SiteState.REGISTERED, None
            hosts = _with_extra_hosts(hosts, extra_hosts)
        elif state in (SiteState.RETIRED, SiteState.PAUSED):
            found = conn.execute(
                "SELECT EXISTS (SELECT 1 FROM watches WHERE site_id = %s AND status = %s) AS watched,"
                " EXISTS (SELECT 1 FROM recipes WHERE site_id = %s AND state = %s) AS has_recipe",
                (site["id"], WatchStatus.ACTIVE, site["id"], RecipeState.ACTIVE),
            ).fetchone()
            if found["watched"]:
                state = SiteState.ACTIVE if found["has_recipe"] else SiteState.REGISTERED
                state_reason = None
        if (state, state_reason, hosts) != (site["state"], site["state_reason"], site["allowed_hosts"]):
            conn.execute(
                "UPDATE sites SET state = %s, state_reason = %s, allowed_hosts = %s, updated_at = now()"
                " WHERE id = %s",
                (state, state_reason, hosts, site["id"]),
            )

    return {
        "site_id": site["id"],
        "watch_id": watch_id,
        "site_state": state,
        "state_reason": state_reason,
        "already_known": already_known,
        "task_id": enqueue(TaskKind.ASSESS, site["id"]) if assess else None,
    }


def update_watch(
    watch_id: int,
    owner_id: str,
    *,
    criteria: Criteria | None = None,
    interval_seconds: int | None = None,
    clear_interval: bool = False,
    status: WatchStatus | None = None,
) -> dict | None:
    """Change the given values of this owner's watch. None when the watch is missing or someone else's.

    `clear_interval` wins over `interval_seconds`. `cursor_reset` in the answer says the criteria differ
    from the stored ones, so the watch has to be pulled from cursor 0 again.
    """
    with connection() as conn:
        watch = _lock_watch(conn, watch_id, owner_id)
        if watch is None:
            return None
        cursor_reset = criteria is not None and criteria != Criteria.model_validate(watch["criteria"])
        watch = conn.execute(
            "UPDATE watches SET criteria = COALESCE(%(criteria)s, criteria),"
            " interval_seconds = CASE WHEN %(clear)s THEN NULL"
            " ELSE COALESCE(%(interval)s, interval_seconds) END,"
            " status = COALESCE(%(status)s, status)"
            " WHERE id = %(watch)s RETURNING *",
            {
                "criteria": None if criteria is None else Jsonb(criteria.model_dump()),
                "clear": clear_interval,
                "interval": interval_seconds,
                "status": status,
                "watch": watch_id,
            },
        ).fetchone()
        refresh_site_after_watch_change(watch["site_id"], conn)
        site = conn.execute(
            "SELECT state, interval_seconds FROM sites WHERE id = %s", (watch["site_id"],)
        ).fetchone()
    return {
        "watch_id": watch_id,
        "site_id": watch["site_id"],
        "status": watch["status"],
        "criteria": watch["criteria"],
        "interval_seconds": watch["interval_seconds"],
        "site_state": site["state"],
        "site_interval_seconds": site["interval_seconds"],
        "cursor_reset": cursor_reset,
    }


def delete_watch(watch_id: int, owner_id: str) -> bool:
    """Delete this owner's watch and its criteria. False when it is missing or someone else's."""
    with connection() as conn:
        watch = _lock_watch(conn, watch_id, owner_id)
        if watch is None:
            return False
        conn.execute("DELETE FROM watches WHERE id = %s", (watch_id,))
        refresh_site_after_watch_change(watch["site_id"], conn)
    return True


def remove_owner(owner_id: str) -> dict:
    """Delete everything held for one owner, in one transaction (PRV-2, SDD 13.4).

    The three statements below cover every place an owner id is stored (AGENTS.md 12). Sites, recipes,
    vacancies, runs and costs stay: they describe public websites.
    """
    _check_owner_id(owner_id)
    with connection() as conn:
        # The sites are locked first, in one order: the order `register_site` and `_lock_watch` take.
        conn.execute(
            "SELECT 1 FROM sites WHERE id IN (SELECT site_id FROM watches WHERE owner_id = %s)"
            " ORDER BY id FOR UPDATE",
            (owner_id,),
        )
        watches = conn.execute(
            "DELETE FROM watches WHERE owner_id = %s RETURNING site_id", (owner_id,)
        ).fetchall()
        # 'removed' also fits the owner id pattern. As an owner it must not count others' rows.
        values = {"owner": owner_id}
        attempts = conn.execute(
            "UPDATE ai_attempts SET hint = NULL, requested_by = 'removed'"
            " WHERE requested_by = %(owner)s AND %(owner)s <> 'removed'",
            values,
        ).rowcount
        recipes = conn.execute(
            "UPDATE recipes SET decided_by = 'removed'"
            " WHERE decided_by = %(owner)s AND %(owner)s <> 'removed'",
            values,
        ).rowcount
        retired = 0
        for site_id in sorted({watch["site_id"] for watch in watches}):
            state = "SELECT state FROM sites WHERE id = %s"
            before = conn.execute(state, (site_id,)).fetchone()["state"]
            refresh_site_after_watch_change(site_id, conn)
            after = conn.execute(state, (site_id,)).fetchone()["state"]
            retired += after == SiteState.RETIRED and before != SiteState.RETIRED
    return {
        "watches_deleted": len(watches),
        "attempts_cleared": attempts,
        "recipes_cleared": recipes,
        "sites_retired": retired,
    }


def _lock_watch(conn: psycopg.Connection, watch_id: int, owner_id: str) -> dict | None:
    """The owner's watch, with its site and then itself locked: the order `register_site` takes them."""
    mine = "SELECT * FROM watches WHERE id = %s AND owner_id = %s"
    watch = conn.execute(mine, (watch_id, owner_id)).fetchone()
    if watch is None:
        return None
    conn.execute("SELECT 1 FROM sites WHERE id = %s FOR UPDATE", (watch["site_id"],))
    return conn.execute(f"{mine} FOR UPDATE", (watch_id, owner_id)).fetchone()


def refresh_site_after_watch_change(site_id: int, conn: psycopg.Connection | None = None) -> None:
    """Bring the site's state, interval and next run in line with its watches (ticket T-509).

    Pass the connection that changed the watch, so that both happen in one transaction.
    """
    with nullcontext(conn) if conn is not None else connection() as conn:
        site = conn.execute("SELECT * FROM sites WHERE id = %s FOR UPDATE", (site_id,)).fetchone()
        watches = conn.execute(
            "SELECT count(*) AS total, count(*) FILTER (WHERE status = %(active)s) AS active,"
            " min(interval_seconds) FILTER (WHERE status = %(active)s) AS shortest"
            " FROM watches WHERE site_id = %(site)s",
            {"active": WatchStatus.ACTIVE, "site": site_id},
        ).fetchone()

        state = site["state"]
        if watches["total"] == 0:
            state = SiteState.RETIRED
        elif watches["active"] == 0:
            if state in (SiteState.ACTIVE, SiteState.NEEDS_ATTENTION):
                state = SiteState.PAUSED
        elif state in (SiteState.PAUSED, SiteState.RETIRED):
            recipe = conn.execute(
                "SELECT 1 FROM recipes WHERE site_id = %s AND state = %s", (site_id, RecipeState.ACTIVE)
            ).fetchone()
            state = SiteState.ACTIVE if recipe else SiteState.REGISTERED

        # The rule of `scheduler.site_interval`, read on this connection so it sees the uncommitted change.
        interval = watches["shortest"] or get_settings().scraper_default_interval_seconds
        interval = max(MIN_INTERVAL_SECONDS, min(MAX_INTERVAL_SECONDS, interval))
        conn.execute(
            "UPDATE sites SET state = %s, state_reason = %s, interval_seconds = %s, updated_at = now()"
            " WHERE id = %s",
            (state, site["state_reason"] if state == site["state"] else None, interval, site_id),
        )
        # A site that needs attention is retried daily, whatever its interval (SDD 11.3).
        if state != SiteState.NEEDS_ATTENTION:
            # A shorter interval pulls the next run forward, never into the past. No finished run: no change.
            conn.execute(
                "UPDATE sites s SET next_run_at = due.at"
                " FROM (SELECT GREATEST(max(finished_at) + make_interval(secs => %(interval)s), now()) AS at"
                " FROM runs WHERE site_id = %(site)s AND kind = %(kind)s"
                " HAVING max(finished_at) IS NOT NULL) AS due"
                " WHERE s.id = %(site)s AND s.next_run_at > due.at",
                {"interval": interval, "site": site_id, "kind": RunKind.COLLECT},
            )
