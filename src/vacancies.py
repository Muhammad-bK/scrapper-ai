"""Vacancies: writing what a run saw (SDD 8.6).

`apply_run_results` is the only writer of new vacancy rows. It runs in one transaction behind an
advisory lock, so `change_seq` numbers are handed out in commit order and a reader never skips one.
"""

from datetime import datetime

import psycopg
from pydantic import BaseModel

from src.config import get_settings
from src.db import connection
from src.identity import canonical_url
from src.models import DetailState, KeyStrength, VacancyEvent
from src.runs import RunCounts

CHANGE_SEQ_LOCK = 724100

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
    "title, location, employment_type, pay, closes_at"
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
) -> bool:
    """Refresh a known vacancy. Returns True when it took a new `change_seq` as a new vacancy."""
    values: dict[str, object]
    if job.detail_fetched and job.detail_ok:
        values = {**_all_field_values(job.fields, company_default), "detail_fetched_at": now}
    else:
        values = dict(_list_field_values(job.fields))
    values.update(
        key_strength=KeyStrength(job.key_strength),
        list_fingerprint=job.list_fingerprint,
        detail_state=state,
        last_seen=now,
        missed_runs=0,
        recipe_version=recipe_version,
    )
    assignments = [f"{name} = %({name})s" for name in values]
    became_full = stored["detail_state"] != DetailState.FULL and state == DetailState.FULL
    if became_full:
        values["last_event"] = VacancyEvent.NEW
        assignments += ["last_event = %(last_event)s", "change_seq = nextval('vacancy_change_seq')"]
    values["id"] = stored["id"]
    conn.execute(f"UPDATE vacancies SET {', '.join(assignments)} WHERE id = %(id)s", values)
    return became_full


def apply_run_results(
    *,
    site_id: int,
    recipe_version: int,
    company_default: str,
    seen: list[SeenJob],
    dropped: int,
    before_first_complete_run: bool,
    now: datetime,
) -> RunCounts:
    """Write one run's jobs into `vacancies` in one transaction (SDD 8.6). Applying it twice changes nothing.

    It never closes a vacancy and never flags a change; those come with the life cycle rules (SDD 13).
    """
    _check(seen)
    min_chars = get_settings().scraper_min_description_chars
    new = incomplete = 0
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
            elif _update(
                conn,
                stored=stored,
                recipe_version=recipe_version,
                company_default=company_default,
                job=job,
                state=state,
                now=now,
            ):
                new += 1
    return RunCounts(seen=len(seen) + dropped, new=new, incomplete=incomplete + dropped)
