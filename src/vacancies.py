"""Vacancies: writing what a run saw, and closing what it no longer shows (SDD 8.6, 13.2).

`apply_run_results` is the only writer of new vacancy rows. It runs in one transaction behind an
advisory lock, so `change_seq` numbers are handed out in commit order and a reader never skips one.
"""

from datetime import datetime

import psycopg
from pydantic import BaseModel

from src.config import get_settings
from src.db import connection
from src.identity import canonical_url
from src.matching import first_failed_check
from src.models import Criteria, DetailState, KeyStrength, VacancyEvent, VacancyStatus
from src.runs import RunCounts
from src.sites import get_watch_for_owner

CHANGE_SEQ_LOCK = 724100
MISSED_RUNS_TO_CLOSE = 2  # SDD 13.2. E-07 decides the final number from the benchmark

# The only fields whose change Job Engine is told about (SDD 13.1). Field and column names are the same.
WATCHED_FIELDS = ("title", "location", "employment_type", "pay", "closes_at")
_LIST_WATCHED_FIELDS = ("title", "location")

# Field name -> column name. `company` and `canonical_url` are handled on their own.
_FIELD_COLUMNS = {
    "title": "title",
    "url": "url",
    "description": "description",
    "location": "location",
    "posting_id": "posting_id",
    "posted_at": "posted_at",
    "closes_at": "closes_at",
    "employment_type": "employment_type",
    "work_arrangement": "work_arrangement",
    "department": "department",
    "pay": "pay",
    "language": "language",
    "updated_at": "source_updated_at",
}

_KNOWN_COLUMNS = (
    "id, vacancy_key, status, detail_state, list_fingerprint, detail_fetched_at, "
    "title, location, employment_type, pay, closes_at, text_removed_at"
)


class SeenJob(BaseModel):
    key: str
    key_strength: KeyStrength
    fields: dict[str, str]
    list_fingerprint: str
    detail_fetched: bool  # a detail page was read in this run, or the recipe has no detail part
    detail_ok: bool  # that read worked


def _known(conn: psycopg.Connection, site_id: int) -> dict[str, dict]:
    rows = conn.execute(f"SELECT {_KNOWN_COLUMNS} FROM vacancies WHERE site_id = %s", (site_id,)).fetchall()
    return {row.pop("vacancy_key"): row for row in rows}


def known_vacancies(site_id: int) -> dict[str, dict]:
    """The site's stored vacancies by key, with the columns a run needs to plan its detail fetches."""
    with connection() as conn:
        return _known(conn, site_id)


def held_back(watch_id: int, owner_id: str, limit: int = 100, offset: int = 0) -> dict | None:
    """The open jobs a watch is not sent, with the reason, newest `last_seen` first (DEL-7).

    None when the watch is missing or not this owner's. `total` equals the pull's `held_back` count.
    """
    watch = get_watch_for_owner(watch_id, owner_id)
    if watch is None:
        return None
    criteria = Criteria.model_validate(watch["criteria"])
    with connection() as conn:
        rows = conn.execute(
            "SELECT title, url, location, first_seen, detail_state, text_removed_at, description,"
            " employment_type, work_arrangement FROM vacancies"
            " WHERE site_id = %s AND status = %s AND detail_state IN (%s, %s)"
            " ORDER BY last_seen DESC, id",
            (watch["site_id"], VacancyStatus.OPEN, DetailState.FULL, DetailState.LISTED_ONLY),
        ).fetchall()
    items = []
    for row in rows:
        reason = _held_back_reason(criteria, row)
        if reason is not None:
            item = {name: row[name] for name in ("title", "url", "location", "first_seen")}
            items.append({**item, "reason": reason})
    return {"total": len(items), "items": items[offset : offset + limit]}


def _held_back_reason(criteria: Criteria, row: dict) -> str | None:
    # A job whose text is not there is never sent (see `_sendable` in delivery), whatever the filter says.
    if row["detail_state"] == DetailState.LISTED_ONLY or row["text_removed_at"] is not None:
        return "not_fetched"
    return first_failed_check(
        criteria, row["title"], row["description"], row["location"],
        row["employment_type"], row["work_arrangement"],
    )


def _new_state(job: SeenJob, stored: dict | None, min_chars: int) -> DetailState:
    if job.detail_fetched and job.detail_ok:
        description = job.fields.get("description", "")
        return DetailState.FULL if len(description) >= min_chars else DetailState.INCOMPLETE
    if job.detail_fetched:
        # A failed read leaves the stored description alone, so a vacancy that is already full stays
        # full. Marking it incomplete would make it "full for the first time" again later (VAC-3).
        if stored is not None and stored["detail_state"] == DetailState.FULL:
            return DetailState.FULL
        return DetailState.INCOMPLETE
    return DetailState(stored["detail_state"]) if stored is not None else DetailState.LISTED_ONLY


def _all_field_values(fields: dict[str, str], company_default: str) -> dict[str, str | None]:
    """Every field column, from a job whose fields are whole. A missing field is stored as empty."""
    values: dict[str, str | None] = {
        column: fields.get(name) or None for name, column in _FIELD_COLUMNS.items()
    }
    values["company"] = fields.get("company") or company_default
    values["canonical_url"] = canonical_url(fields["url"])
    return values


def _list_field_values(fields: dict[str, str]) -> dict[str, str]:
    """Only the columns whose fields this run read, never the description: the detail columns stay."""
    values = {
        column: fields[name]
        for name, column in _FIELD_COLUMNS.items()
        if name != "description" and fields.get(name)
    }
    if fields.get("company"):
        values["company"] = fields["company"]
    values["canonical_url"] = canonical_url(fields["url"])
    return values


def _check(seen: list[SeenJob]) -> None:
    keys: set[str] = set()
    for job in seen:
        if job.key in keys:
            raise ValueError("each seen job needs its own vacancy key")
        keys.add(job.key)
        if not job.fields.get("title") or not job.fields.get("url"):
            raise ValueError("a seen job needs a title and a URL")


def _squash(value: str | None) -> str:
    return " ".join((value or "").split())


def changed_watched_fields(stored: dict, new_fields: dict[str, str], detail_read: bool) -> list[str]:
    """The watched fields that really changed, in the order of `WATCHED_FIELDS` (SDD 13.1).

    Both values must be present. Without a detail read only `title` and `location` are compared.
    """
    changed = []
    for name in WATCHED_FIELDS:
        if not detail_read and name not in _LIST_WATCHED_FIELDS:
            continue
        old, new = _squash(stored.get(name)), _squash(new_fields.get(name))
        if old and new and old != new:
            changed.append(name)
    return changed


def _keep_unread(values: dict[str, object], stored: dict, list_fingerprint: str) -> None:
    """Drop the watched values this run cannot vouch for, so the stored ones stay.

    For a full vacancy seen without a detail read, that is every watched field outside the list pair:
    writing it quietly would hide the change from the next detail read. With the same list fingerprint
    the list shows nothing new either, and a list spelling must not replace the job page's one.
    """
    same_list = stored["list_fingerprint"] == list_fingerprint
    for name in WATCHED_FIELDS:
        if stored[name] and (same_list or name not in _LIST_WATCHED_FIELDS):
            values.pop(name, None)


def _insert(
    conn: psycopg.Connection,
    *,
    site_id: int,
    recipe_version: int,
    company_default: str,
    job: SeenJob,
    state: DetailState,
    before_first_complete_run: bool,
    now: datetime,
) -> None:
    values = {
        **_all_field_values(job.fields, company_default),
        "site_id": site_id,
        "vacancy_key": job.key,
        "key_strength": KeyStrength(job.key_strength),
        "detail_state": state,
        "first_seen": now,
        "last_seen": now,
        "present_at_setup": before_first_complete_run,
        "last_event": VacancyEvent.NEW,
        "list_fingerprint": job.list_fingerprint,
        "detail_fetched_at": now if job.detail_fetched else None,
        "recipe_version": recipe_version,
    }
    columns = ", ".join([*values, "change_seq"])
    placeholders = ", ".join([*(f"%({name})s" for name in values), "nextval('vacancy_change_seq')"])
    conn.execute(f"INSERT INTO vacancies ({columns}) VALUES ({placeholders})", values)


def _update(
    conn: psycopg.Connection,
    *,
    stored: dict,
    recipe_version: int,
    company_default: str,
    job: SeenJob,
    state: DetailState,
    now: datetime,
) -> VacancyEvent | None:
    """Refresh a known vacancy. Returns the event when it took a new `change_seq`, else None."""
    detail_read = job.detail_fetched and job.detail_ok
    values: dict[str, object]
    if detail_read:
        values = {**_all_field_values(job.fields, company_default), "detail_fetched_at": now}
        # A fresh read brings back text that retention removed from a closed vacancy (SDD 13.4).
        values["text_removed_at"] = None
    else:
        values = dict(_list_field_values(job.fields))
        if stored["detail_state"] == DetailState.FULL:
            _keep_unread(values, stored, job.list_fingerprint)
    values.update(
        key_strength=KeyStrength(job.key_strength),
        list_fingerprint=job.list_fingerprint,
        detail_state=state,
        last_seen=now,
        missed_runs=0,
        recipe_version=recipe_version,
    )
    event = None
    if stored["status"] == VacancyStatus.CLOSED:
        # A return (SDD 13.2). A vacancy never delivered stays "new" once it becomes full (VAC-3).
        values.update(status=VacancyStatus.OPEN, closed_at=None, changed_fields=[])
        never_full = stored["detail_state"] != DetailState.FULL
        event = VacancyEvent.NEW if never_full and state == DetailState.FULL else VacancyEvent.REOPENED
    elif stored["detail_state"] != DetailState.FULL:
        # Never delivered, so there is nothing to flag: when it becomes full it is new (VAC-3).
        if state == DetailState.FULL:
            event = VacancyEvent.NEW
    elif stored["status"] == VacancyStatus.OPEN:
        # Without a detail read, an unchanged list has nothing new to compare (see `_keep_unread`).
        nothing_read = not detail_read and stored["list_fingerprint"] == job.list_fingerprint
        changed = changed_watched_fields(stored, {} if nothing_read else job.fields, detail_read)
        if changed:
            event = VacancyEvent.CHANGED
            values["changed_fields"] = changed
    assignments = [f"{name} = %({name})s" for name in values]
    if event is not None:
        values["last_event"] = event
        assignments += ["last_event = %(last_event)s", "change_seq = nextval('vacancy_change_seq')"]
    values["id"] = stored["id"]
    conn.execute(f"UPDATE vacancies SET {', '.join(assignments)} WHERE id = %(id)s", values)
    return event


def _close_missing(conn: psycopg.Connection, site_id: int, seen: list[SeenJob], now: datetime) -> int:
    """One more miss for each open vacancy this run did not see; close those at the limit (SDD 13.2)."""
    closes = "missed_runs + 1 >= %(limit)s"
    rows = conn.execute(
        f"""
        UPDATE vacancies SET missed_runs = missed_runs + 1,
            status = CASE WHEN {closes} THEN 'closed' ELSE status END,
            closed_at = CASE WHEN {closes} THEN %(now)s ELSE closed_at END,
            last_event = CASE WHEN {closes} THEN 'closed' ELSE last_event END,
            changed_fields = CASE WHEN {closes} THEN '{{}}' ELSE changed_fields END,
            change_seq = CASE WHEN {closes} THEN nextval('vacancy_change_seq') ELSE change_seq END
        WHERE site_id = %(site_id)s AND status = 'open' AND vacancy_key <> ALL(%(keys)s::text[])
        RETURNING status
        """,
        {"limit": MISSED_RUNS_TO_CLOSE, "now": now, "site_id": site_id, "keys": [job.key for job in seen]},
    ).fetchall()
    return sum(row["status"] == VacancyStatus.CLOSED for row in rows)


def apply_run_results(
    *,
    site_id: int,
    recipe_version: int,
    company_default: str,
    seen: list[SeenJob],
    dropped: int,
    before_first_complete_run: bool,
    now: datetime,
    complete: bool = False,
) -> RunCounts:
    """Write one run's jobs into `vacancies` in one transaction (SDD 8.6, 13.1, 13.2).

    Applying the seen jobs twice changes nothing. Only a `complete` run counts misses and closes (13.2).
    """
    _check(seen)
    min_chars = get_settings().scraper_min_description_chars
    new = changed = incomplete = 0
    with connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (CHANGE_SEQ_LOCK,))
        known = _known(conn, site_id)
        for job in seen:
            stored = known.get(job.key)
            state = _new_state(job, stored, min_chars)
            if state == DetailState.INCOMPLETE:
                incomplete += 1
            if stored is None:
                _insert(
                    conn,
                    site_id=site_id,
                    recipe_version=recipe_version,
                    company_default=company_default,
                    job=job,
                    state=state,
                    before_first_complete_run=before_first_complete_run,
                    now=now,
                )
                new += 1
            else:
                event = _update(
                    conn,
                    stored=stored,
                    recipe_version=recipe_version,
                    company_default=company_default,
                    job=job,
                    state=state,
                    now=now,
                )
                new += event == VacancyEvent.NEW
                changed += event == VacancyEvent.CHANGED
        closed = _close_missing(conn, site_id, seen, now) if complete else 0
    incomplete += dropped
    return RunCounts(seen=len(seen) + dropped, new=new, changed=changed, incomplete=incomplete, closed=closed)
