"""Closing and return (ticket T-505, SDD 13.2, VAC-7)."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from src.collect import collect_site
from src.db import connection
from src.delivery import coverage, pull
from src.fetch import RecordedFetcher
from src.identity import list_fingerprint
from src.models import Criteria, KeyStrength, RecipeOrigin
from src.recipes import decide_recipe, save_recipe
from src.runs import RunCounts, get_run
from src.sites import create_site, create_watch
from src.vacancies import MISSED_RUNS_TO_CLOSE, SeenJob, apply_run_results
from tests.fixture_sites import FIXTURES, fixture_fetcher, fixture_recipe

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
LONG = "A long and honest description of an invented job at an invented company. " * 4
SHORT = "Too short."
OWNER = "owner-a"
HOST = "careers.example.test"
LIST_1 = f"https://{HOST}/jobs?page=1"


def _job(number: int, *, description: str = LONG) -> SeenJob:
    list_fields = {"title": f"Invented role {number}", "url": f"https://{HOST}/jobs/{number}"}
    return SeenJob(
        key=f"id:{number}",
        key_strength=KeyStrength.STRONG,
        fields={**list_fields, "description": description},
        list_fingerprint=list_fingerprint(list_fields),
        detail_fetched=True,
        detail_ok=True,
    )


def _apply(site_id: int, seen: list[SeenJob], *, complete: bool = True, hours: int = 0) -> RunCounts:
    return apply_run_results(
        site_id=site_id,
        recipe_version=1,
        company_default="Example Ltd",
        seen=seen,
        dropped=0,
        before_first_complete_run=False,
        now=NOW + timedelta(hours=hours),
        complete=complete,
    )


def _rows(site_id: int) -> dict[str, dict]:
    with connection() as conn:
        rows = conn.execute("SELECT * FROM vacancies WHERE site_id = %s", (site_id,)).fetchall()
    return {row["vacancy_key"]: row for row in rows}


@pytest.fixture
def site(db: str) -> int:
    """A site with three full vacancies, 1 to 3, after one complete run."""
    site_id = create_site(f"https://{HOST}/jobs", "Example Ltd", [HOST])
    _apply(site_id, [_job(1), _job(2), _job(3)])
    return site_id


def _watch(site_id: int) -> int:
    return create_watch(site_id, OWNER, Criteria())


def test_the_number_is_two() -> None:
    assert MISSED_RUNS_TO_CLOSE == 2


# --- Closing ---


def test_missing_from_one_complete_run_stays_open(site: int) -> None:
    counts = _apply(site, [_job(1), _job(2)], hours=1)

    row = _rows(site)["id:3"]
    assert row["status"] == "open"
    assert row["missed_runs"] == 1
    assert row["closed_at"] is None
    assert counts.closed == 0
    assert _rows(site)["id:1"]["missed_runs"] == 0


def test_missing_from_two_complete_runs_closes(site: int) -> None:
    _apply(site, [_job(1), _job(2)], hours=1)
    before = _rows(site)["id:3"]["change_seq"]

    counts = _apply(site, [_job(1), _job(2)], hours=2)

    row = _rows(site)["id:3"]
    assert row["status"] == "closed"
    assert row["closed_at"] == NOW + timedelta(hours=2)
    assert row["last_event"] == "closed"
    assert row["changed_fields"] == []
    assert row["missed_runs"] == 2
    assert row["change_seq"] > before
    assert counts.closed == 1
    others = _rows(site)
    assert others["id:1"]["status"] == others["id:2"]["status"] == "open"


def test_a_closed_vacancy_is_not_counted_again(site: int) -> None:
    for hours in (1, 2):
        _apply(site, [_job(1), _job(2)], hours=hours)
    closed = _rows(site)["id:3"]

    counts = _apply(site, [_job(1), _job(2)], hours=3)

    assert counts.closed == 0
    assert _rows(site)["id:3"] == closed


def test_pull_after_the_old_cursor_returns_the_closed_vacancy(site: int) -> None:
    watch_id = _watch(site)
    cursor = pull(watch_id, OWNER, 0).cursor
    for hours in (1, 2):
        _apply(site, [_job(1), _job(2)], hours=hours)

    result = pull(watch_id, OWNER, cursor)

    assert [(row["vacancy_key"], row["event"], row["status"]) for row in result.vacancies] == [
        ("id:3", "closed", "closed")
    ]
    assert result.cursor > cursor


def test_missing_once_then_seen_again(site: int) -> None:
    _apply(site, [_job(1), _job(2)], hours=1)
    before = _rows(site)["id:3"]

    _apply(site, [_job(1), _job(2), _job(3)], hours=2)

    row = _rows(site)["id:3"]
    assert row["status"] == "open"
    assert row["missed_runs"] == 0
    assert row["last_event"] == "new"
    assert row["change_seq"] == before["change_seq"]


def test_incomplete_runs_count_no_miss(site: int) -> None:
    for hours in (1, 2, 3):
        counts = _apply(site, [_job(1)], complete=False, hours=hours)
        assert counts.closed == 0

    rows = _rows(site)
    assert all(row["status"] == "open" and row["missed_runs"] == 0 for row in rows.values())


def test_incomplete_run_between_two_complete_runs(site: int) -> None:
    _apply(site, [_job(1), _job(2)], hours=1)
    _apply(site, [_job(1), _job(2)], complete=False, hours=2)
    assert _rows(site)["id:3"]["status"] == "open"
    assert _rows(site)["id:3"]["missed_runs"] == 1

    counts = _apply(site, [_job(1), _job(2)], hours=3)

    assert _rows(site)["id:3"]["status"] == "closed"
    assert counts.closed == 1


# --- Return ---


def test_a_closed_vacancy_seen_again_reopens(site: int) -> None:
    watch_id = _watch(site)
    for hours in (1, 2):
        _apply(site, [_job(1), _job(2)], hours=hours)
    closed = _rows(site)["id:3"]
    cursor = pull(watch_id, OWNER, 0).cursor

    counts = _apply(site, [_job(1), _job(2), _job(3)], hours=3)

    row = _rows(site)["id:3"]
    assert row["status"] == "open"
    assert row["closed_at"] is None
    assert row["missed_runs"] == 0
    assert row["last_event"] == "reopened"
    assert row["change_seq"] > closed["change_seq"]
    assert counts.closed == 0 and counts.new == 0
    result = pull(watch_id, OWNER, cursor)
    assert [(item["vacancy_key"], item["event"], item["status"]) for item in result.vacancies] == [
        ("id:3", "reopened", "open")
    ]


def test_a_return_also_happens_in_an_incomplete_run(site: int) -> None:
    for hours in (1, 2):
        _apply(site, [_job(1), _job(2)], hours=hours)

    _apply(site, [_job(3)], complete=False, hours=3)

    row = _rows(site)["id:3"]
    assert row["status"] == "open" and row["last_event"] == "reopened"
    assert _rows(site)["id:1"]["missed_runs"] == 0


def test_a_vacancy_never_full_closes_and_is_never_pulled(site: int) -> None:
    watch_id = _watch(site)
    _apply(site, [_job(1), _job(2), _job(3), _job(4, description=SHORT)], hours=1)
    cursor = pull(watch_id, OWNER, 0).cursor
    for hours in (2, 3):
        _apply(site, [_job(1), _job(2), _job(3)], hours=hours)

    row = _rows(site)["id:4"]
    assert row["status"] == "closed" and row["detail_state"] == "incomplete"
    assert pull(watch_id, OWNER, cursor).vacancies == []
    assert pull(watch_id, OWNER, 0).vacancies and all(
        item["vacancy_key"] != "id:4" for item in pull(watch_id, OWNER, 0).vacancies
    )


def test_a_never_full_vacancy_that_returns_full_is_new(site: int) -> None:
    _apply(site, [_job(1), _job(4, description=SHORT)], hours=1)
    for hours in (2, 3):
        _apply(site, [_job(1)], hours=hours)
    assert _rows(site)["id:4"]["status"] == "closed"

    counts = _apply(site, [_job(1), _job(4)], hours=4)

    row = _rows(site)["id:4"]
    assert row["status"] == "open" and row["detail_state"] == "full"
    assert row["last_event"] == "new"
    assert counts.new == 1


# --- Empty runs, other sites, coverage ---


def test_two_successful_empty_runs_close_every_open_vacancy(site: int) -> None:
    first = _apply(site, [], hours=1)
    second = _apply(site, [], hours=2)

    assert first.closed == 0 and second.closed == 3
    assert all(row["status"] == "closed" for row in _rows(site).values())


def test_vacancies_of_another_site_are_not_touched(site: int) -> None:
    other = create_site("https://jobs.example.test/careers", "Other Ltd", ["jobs.example.test"])
    _apply(other, [_job(1), _job(2)])
    before = _rows(other)

    for hours in (1, 2):
        _apply(site, [], hours=hours)

    assert _rows(other) == before


def test_coverage_leaves_out_the_closed_vacancy(site: int) -> None:
    assert coverage(site, Criteria()).collected == 3
    for hours in (1, 2):
        _apply(site, [_job(1), _job(2)], hours=hours)

    counts = coverage(site, Criteria())

    assert counts.collected == 2 and counts.matched == 2 and counts.held_back == 0


# --- Through collect_site ---


def _make_fixture_site() -> int:
    recipe = fixture_recipe("simple_html")
    site_id = create_site(recipe.start_urls[0], "Example Orbit Labs", [HOST])
    row = save_recipe(site_id, recipe, RecipeOrigin.HAND)
    decide_recipe(site_id, row["version"], True, OWNER)
    create_watch(site_id, OWNER, Criteria())
    return site_id


def _pages_without_102() -> dict[str, tuple[str, str]]:
    directory = FIXTURES / "simple_html"
    entries = json.loads((directory / "pages.json").read_text(encoding="utf-8"))
    pages = {
        entry["url"]: (entry["content_type"], (directory / entry["file"]).read_text(encoding="utf-8"))
        for entry in entries
    }
    content_type, body = pages[LIST_1]
    row = (
        '<tr class="job-row"><td><a class="job-link" href="/job/102">Senior Data Engineer</a></td>'
        '<td class="location">Berlin</td></tr>\n'
    )
    assert row in body and "5 jobs" in body
    pages[LIST_1] = (content_type, body.replace(row, "").replace("5 jobs", "4 jobs"))
    return pages


def _by_posting_id(site_id: int) -> dict[str, dict]:
    return {row["posting_id"]: row for row in _rows(site_id).values()}


def test_collect_site_closes_a_removed_job(db: str) -> None:
    site_id = _make_fixture_site()
    collect_site(site_id, fixture_fetcher("simple_html"), NOW)

    first = get_run(collect_site(site_id, RecordedFetcher(_pages_without_102()), NOW + timedelta(hours=6)))
    assert first["outcome"] == "results" and first["complete"] is True
    assert first["closed_count"] == 0
    assert _by_posting_id(site_id)["102"]["status"] == "open"

    second = get_run(collect_site(site_id, RecordedFetcher(_pages_without_102()), NOW + timedelta(hours=12)))

    assert second["closed_count"] == 1
    rows = _by_posting_id(site_id)
    assert rows["102"]["status"] == "closed"
    assert rows["102"]["closed_at"] == NOW + timedelta(hours=12)
    assert {key: row["status"] for key, row in rows.items() if key != "102"} == {
        "101": "open",
        "103": "open",
        "104": "open",
        "105": "open",
    }


def test_a_failed_run_changes_no_vacancy(db: str) -> None:
    site_id = _make_fixture_site()
    collect_site(site_id, fixture_fetcher("simple_html"), NOW)
    collect_site(site_id, RecordedFetcher(_pages_without_102()), NOW + timedelta(hours=6))
    before = _rows(site_id)
    assert _by_posting_id(site_id)["102"]["missed_runs"] == 1
    broken = _pages_without_102()
    content_type, body = broken[LIST_1]
    broken[LIST_1] = (content_type, body.replace('<table id="results">', "<table>"))

    for hours in (12, 18):
        run = get_run(collect_site(site_id, RecordedFetcher(broken), NOW + timedelta(hours=hours)))
        assert run["outcome"] == "total_failure" and run["complete"] is False
        assert run["closed_count"] == 0

    assert _rows(site_id) == before
