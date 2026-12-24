"""Change flags on watched fields (ticket T-504, SDD 13.1)."""

from datetime import UTC, datetime, timedelta

import pytest

from src.db import connection
from src.delivery import pull
from src.identity import list_fingerprint
from src.models import Criteria, KeyStrength
from src.runs import RunCounts
from src.sites import create_site, create_watch
from src.vacancies import (
    WATCHED_FIELDS,
    SeenJob,
    apply_run_results,
    changed_watched_fields,
)

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
LONG = "A long and honest description of an invented job. " * 6  # 300 characters


# --- The pure function ---


def test_watched_fields() -> None:
    assert WATCHED_FIELDS == ("title", "location", "employment_type", "pay", "closes_at")


@pytest.mark.parametrize(
    ("stored", "new", "expected"),
    [
        ({"title": "A"}, {"title": "B"}, ["title"]),
        ({"pay": "1", "location": "Here"}, {"pay": "2", "location": "There"}, ["location", "pay"]),
        ({"location": "Munich "}, {"location": "Munich"}, []),
        ({"title": "Data  \n Engineer"}, {"title": "Data Engineer"}, []),
        ({"location": "munich"}, {"location": "Munich"}, ["location"]),
        ({"location": None}, {"location": "Berlin"}, []),
        ({"location": ""}, {"location": "Berlin"}, []),
        ({"location": "Berlin"}, {}, []),
        ({"location": "Berlin"}, {"location": "  "}, []),
        ({"title": "A"}, {"title": "A", "description": "new"}, []),
    ],
)
def test_changed_watched_fields(stored: dict, new: dict[str, str], expected: list[str]) -> None:
    assert changed_watched_fields(stored, new, detail_read=True) == expected


def test_without_a_detail_read_only_the_list_pair_is_compared() -> None:
    stored = {name: "old" for name in WATCHED_FIELDS}
    new = {name: "new" for name in WATCHED_FIELDS}
    assert changed_watched_fields(stored, new, detail_read=False) == ["title", "location"]
    assert changed_watched_fields(stored, new, detail_read=True) == list(WATCHED_FIELDS)


# --- With the database ---


def _job(
    *,
    title: str = "Invented role",
    description: str = LONG,
    detail_fetched: bool = True,
    detail_ok: bool = True,
    list_extra: dict[str, str] | None = None,
    **detail: str,
) -> SeenJob:
    """One job. `title` is the list title; `detail` values are laid on top when the detail is read."""
    list_fields = {"title": title, "url": "https://careers.example.test/jobs/1", **(list_extra or {})}
    fields = dict(list_fields)
    if detail_fetched and detail_ok:
        fields |= {"description": description, **detail}
    return SeenJob(
        key="id:1",
        key_strength=KeyStrength.STRONG,
        fields=fields,
        list_fingerprint=list_fingerprint(list_fields),
        detail_fetched=detail_fetched,
        detail_ok=detail_ok,
    )


@pytest.fixture
def site(db: str) -> int:
    return create_site("https://careers.example.test/jobs", "Example Ltd", ["careers.example.test"])


def _apply(site_id: int, job: SeenJob, hours: int = 0) -> RunCounts:
    return apply_run_results(
        site_id=site_id,
        recipe_version=1,
        company_default="Example Ltd",
        seen=[job],
        dropped=0,
        before_first_complete_run=False,
        now=NOW + timedelta(hours=hours),
    )


def _row() -> dict:
    with connection() as conn:
        return conn.execute("SELECT * FROM vacancies").fetchone()


def test_a_title_change_is_flagged_and_pulled(site: int) -> None:
    watch_id = create_watch(site, "owner-a", Criteria())
    _apply(site, _job())
    first = pull(watch_id, "owner-a", 0)
    before = _row()

    counts = _apply(site, _job(title="Invented role, renamed"), hours=1)

    row = _row()
    assert counts == RunCounts(seen=1, new=0, changed=1)
    assert row["last_event"] == "changed"
    assert row["changed_fields"] == ["title"]
    assert row["change_seq"] > before["change_seq"]
    after = pull(watch_id, "owner-a", first.cursor)
    assert [(v["event"], v["title"], v["changed_fields"]) for v in after.vacancies] == [
        ("changed", "Invented role, renamed", ["title"])
    ]

    quiet = _apply(site, _job(title="Invented role, renamed"), hours=2)

    assert quiet.changed == 0
    assert _row()["change_seq"] == row["change_seq"]
    assert _row()["changed_fields"] == ["title"]
    assert pull(watch_id, "owner-a", after.cursor).vacancies == []


def test_only_the_description_changes(site: int) -> None:
    _apply(site, _job())
    before = _row()
    counts = _apply(site, _job(description=LONG + "More.", department="Invented"), hours=1)
    row = _row()
    assert row["description"] == LONG + "More."
    assert row["change_seq"] == before["change_seq"]
    assert row["last_event"] == "new"
    assert counts.changed == 0


@pytest.mark.parametrize("first_read", [False, True])
def test_a_vacancy_that_was_never_full_is_updated_quietly(site: int, first_read: bool) -> None:
    # `listed_only` when the detail was not read, `incomplete` when its description was too short.
    _apply(site, _job(detail_fetched=first_read, description="short"))
    before = _row()
    counts = _apply(site, _job(title="Renamed", detail_fetched=False), hours=1)
    row = _row()
    assert row["title"] == "Renamed"
    assert row["change_seq"] == before["change_seq"]
    assert row["last_event"] == "new"
    assert counts.changed == 0


def test_a_vacancy_that_becomes_full_is_new_with_no_changed_fields(site: int) -> None:
    _apply(site, _job(detail_fetched=False))
    counts = _apply(site, _job(title="Renamed"), hours=1)
    row = _row()
    assert (row["last_event"], row["changed_fields"]) == ("new", [])
    assert (counts.new, counts.changed) == (1, 0)


def test_closes_at_on_the_detail_page(site: int) -> None:
    _apply(site, _job(closes_at="2026-12-31"))
    counts = _apply(site, _job(closes_at="2027-01-15"), hours=1)
    assert _row()["changed_fields"] == ["closes_at"]
    assert _row()["closes_at"] == "2027-01-15"
    assert counts.changed == 1


def test_changed_fields_holds_only_the_latest_change(site: int) -> None:
    _apply(site, _job(pay="Invented 1"))
    _apply(site, _job(title="Renamed", pay="Invented 1"), hours=1)
    first = _row()
    _apply(site, _job(title="Renamed", pay="Invented 2"), hours=2)
    row = _row()
    assert row["changed_fields"] == ["pay"]
    assert row["change_seq"] > first["change_seq"]


def test_a_value_that_appears_is_saved_quietly(site: int) -> None:
    _apply(site, _job())
    before = _row()
    _apply(site, _job(location="Invented town"), hours=1)
    assert _row()["location"] == "Invented town"
    assert _row()["change_seq"] == before["change_seq"]


def test_a_list_spelling_does_not_replace_the_job_page_one(site: int) -> None:
    # The list and the job page spell title and location differently. Nothing on the site changes.
    listed = {"location": "Town"}
    page = {"title": "Invented role (all genders)", "location": "Town, Country"}
    job = _job(list_extra=listed)
    job.fields.update(page)
    _apply(site, job)
    before = _row()

    for hours, ok in ((1, False), (2, True)):  # not picked for a detail read, then one that fails
        counts = _apply(site, _job(list_extra=listed, detail_fetched=ok, detail_ok=not ok), hours=hours)
        assert counts.changed == 0
        row = _row()
        assert (row["title"], row["location"]) == (page["title"], page["location"])
        assert row["change_seq"] == before["change_seq"]


@pytest.mark.parametrize("name", ["employment_type", "pay", "closes_at"])
def test_an_unread_value_waits_for_the_detail_read(site: int, name: str) -> None:
    _apply(site, _job(**{name: "old"}))
    before = _row()

    unread = _job(detail_fetched=False, list_extra={name: "new"})
    assert _apply(site, unread, hours=1).changed == 0
    assert _row()[name] == "old"
    assert _row()["change_seq"] == before["change_seq"]

    read = _job(list_extra={name: "new"})
    assert _apply(site, read, hours=2).changed == 1
    assert _row()[name] == "new"
    assert _row()["changed_fields"] == [name]
