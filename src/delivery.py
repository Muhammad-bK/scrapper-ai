"""Delivery: pulling one watch's vacancies after a cursor (SDD 9.3, 10.2).

`pull` only reads. Gap-free cursors rest on `apply_run_results` in `src/vacancies.py`: it hands out
`change_seq` numbers behind an advisory lock, so they become visible in order and never out of turn.
"""

from datetime import UTC, datetime

import psycopg
from pydantic import BaseModel

from src.db import connection
from src.matching import matches
from src.models import Criteria, DetailState, RunKind, VacancyEvent, VacancyStatus
from src.sites import get_watch_for_owner

# The keys of one vacancy in the pull answer, in the order of SDD 10.2. `event` is worked out.
_PULL_COLUMNS = (
    "site_id", "vacancy_key", "key_strength", "status", "title", "url", "canonical_url", "company",
    "location", "description", "posting_id", "posted_at", "source_updated_at", "closes_at",
    "employment_type", "work_arrangement", "department", "pay", "language", "first_seen", "last_seen",
    "present_at_setup", "changed_fields", "recipe_version",
)  # fmt: skip
_MATCH_COLUMNS = (
    "title, description, location, employment_type, work_arrangement, detail_state, text_removed_at"
)


class Coverage(BaseModel):
    collected: int
    matched: int
    held_back: int
    incomplete: int


class PullResult(BaseModel):
    cursor: int
    has_more: bool
    vacancies: list[dict]
    coverage: Coverage
    last_run: dict | None


def _utc(moment: datetime | None) -> str | None:
    return None if moment is None else moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def vacancy_matches(criteria: Criteria, row: dict) -> bool:
    """The loose filter (SDD 9.2) applied to one stored vacancy."""
    return matches(
        criteria,
        row["title"],
        row["description"],
        row["location"],
        row["employment_type"],
        row["work_arrangement"],
    )


def _sendable(criteria: Criteria, row: dict) -> bool:
    """Full, its text still there, and matching: what a pull sends and what `matched` counts."""
    return (
        row["detail_state"] == DetailState.FULL
        and row["text_removed_at"] is None
        and vacancy_matches(criteria, row)
    )


def _coverage(conn: psycopg.Connection, site_id: int, criteria: Criteria) -> Coverage:
    rows = conn.execute(
        f"SELECT {_MATCH_COLUMNS} FROM vacancies WHERE site_id = %s AND status = %s",
        (site_id, VacancyStatus.OPEN),
    ).fetchall()
    collected = sum(row["detail_state"] in (DetailState.FULL, DetailState.LISTED_ONLY) for row in rows)
    matched = sum(_sendable(criteria, row) for row in rows)
    incomplete = sum(row["detail_state"] == DetailState.INCOMPLETE for row in rows)
    return Coverage(
        collected=collected, matched=matched, held_back=collected - matched, incomplete=incomplete
    )


def coverage(site_id: int, criteria: Criteria) -> Coverage:
    """Counts over the site's open vacancies, so `matched + held_back == collected` (DEL-4)."""
    with connection() as conn:
        return _coverage(conn, site_id, criteria)


def _last_run(conn: psycopg.Connection, site_id: int) -> dict | None:
    row = conn.execute(
        """
        SELECT id AS run_id, finished_at, outcome, reason, completeness, seen_count, site_count
        FROM runs WHERE site_id = %s AND kind = %s AND finished_at IS NOT NULL
        ORDER BY finished_at DESC, id DESC LIMIT 1
        """,
        (site_id, RunKind.COLLECT),
    ).fetchone()
    return None if row is None else {**row, "finished_at": _utc(row["finished_at"])}


def _as_sent(row: dict) -> dict:
    sent = {name: row[name] for name in _PULL_COLUMNS}
    sent["event"] = VacancyEvent.CLOSED.value if row["status"] == VacancyStatus.CLOSED else row["last_event"]
    sent["first_seen"] = _utc(row["first_seen"])
    sent["last_seen"] = _utc(row["last_seen"])
    sent["changed_fields"] = list(row["changed_fields"])
    return sent


def pull(watch_id: int, owner_id: str, cursor: int, limit: int = 200) -> PullResult | None:
    """One watch's matching vacancies after `cursor` (SDD 9.3). None when the watch is missing or not
    this owner's. It only reads, so a repeated pull with the same cursor is safe (DEL-5)."""
    if cursor < 0 or limit < 1:
        raise ValueError("cursor must be 0 or more and limit at least 1")
    watch = get_watch_for_owner(watch_id, owner_id)
    if watch is None:
        return None
    site_id = watch["site_id"]
    criteria = Criteria.model_validate(watch["criteria"])
    with connection() as conn:
        # One read-only snapshot, so the rows, the counts and the last run agree with each other.
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        rows = conn.execute(
            f"""
            SELECT {", ".join(_PULL_COLUMNS)}, last_event, change_seq, {_MATCH_COLUMNS}
            FROM vacancies WHERE site_id = %s AND change_seq > %s
            ORDER BY change_seq LIMIT %s
            """,
            (site_id, cursor, limit),
        ).fetchall()
        counts = _coverage(conn, site_id, criteria)
        last_run = _last_run(conn, site_id)
    return PullResult(
        cursor=rows[-1]["change_seq"] if rows else cursor,
        has_more=len(rows) == limit,
        vacancies=[_as_sent(row) for row in rows if _sendable(criteria, row)],
        coverage=counts,
        last_run=last_run,
    )
