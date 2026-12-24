"""The weekly re-read of known job pages (ticket T-506, SDD 8.5)."""

from datetime import datetime, timedelta

import pytest

from src import collect
from src.collect import collect_site
from src.fetch import RecordedFetcher
from src.models import Limits, RecipeOrigin
from src.recipes import decide_recipe, save_recipe
from src.runs import get_run
from tests.fixture_sites import fixture_fetcher, fixture_recipe
from tests.test_collect import (
    LIST_URLS,
    NOW,
    OWNER,
    details_requested,
    fixture_pages,
    job_url,
    make_site,
    replace_page,
    vacancies,
)

FULL = (101, 102, 103, 104)


def day(number: int) -> datetime:
    return NOW + timedelta(days=number)


def run_at(site_id: int, number: int, fetcher: RecordedFetcher | None = None) -> tuple[dict, list[str]]:
    """Run the site `number` days after the start. Returns the run and the job pages it asked for."""
    fetcher = fetcher if fetcher is not None else fixture_fetcher("simple_html")
    run = get_run(collect_site(site_id, fetcher, day(number)))
    return run, details_requested(fetcher)


def read_times(site_id: int) -> dict[str, datetime]:
    return {posting_id: row["detail_fetched_at"] for posting_id, row in vacancies(site_id).items()}


def with_closing_date(date: str) -> dict[str, tuple[str, str]]:
    """The fixture's pages, with job 101 stating its closing date as structured data."""
    pages = fixture_pages("simple_html")
    posting = f'{{"@type": "JobPosting", "validThrough": "{date}"}}'
    script = f'<script type="application/ld+json">{posting}</script>'
    replace_page(pages, job_url(101), "</head>", f"{script}</head>")
    return pages


def test_full_jobs_are_read_again_after_a_week(db: str) -> None:
    site_id = make_site()
    run_at(site_id, 0)

    assert run_at(site_id, 1)[1] == [job_url(105)]

    run, requested = run_at(site_id, 8)
    assert requested == [job_url(105), *(job_url(n) for n in FULL)]
    assert run["outcome"] == "results"
    assert run["new_count"] == 0 and run["changed_count"] == 0
    assert all(read_times(site_id)[str(n)] == day(8) for n in FULL)

    assert run_at(site_id, 9)[1] == [job_url(105)]


def test_a_job_read_exactly_a_week_ago_waits(db: str) -> None:
    site_id = make_site()
    run_at(site_id, 0)

    assert run_at(site_id, collect.REREAD_AFTER_DAYS)[1] == [job_url(105)]


def test_the_number_of_rereads_in_one_run_is_limited(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(collect, "REREAD_PER_RUN", 2)
    site_id = make_site()
    run_at(site_id, 0)

    assert run_at(site_id, 8)[1] == [job_url(n) for n in (105, 101, 102)]
    assert run_at(site_id, 9)[1] == [job_url(n) for n in (105, 103, 104)]


def test_the_oldest_read_comes_first(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(collect, "REREAD_PER_RUN", 2)
    site_id = make_site()
    run_at(site_id, 0)
    run_at(site_id, 8)  # reads 101 and 102 again

    assert run_at(site_id, 30)[1] == [job_url(n) for n in (105, 103, 104)]


def test_a_new_closing_date_is_flagged(db: str) -> None:
    site_id = make_site()
    run_at(site_id, 0, RecordedFetcher(with_closing_date("2027-01-31")))

    run, _ = run_at(site_id, 8, RecordedFetcher(with_closing_date("2027-02-28")))

    row = vacancies(site_id)["101"]
    assert run["changed_count"] == 1
    assert row["last_event"] == "changed"
    assert row["changed_fields"] == ["closes_at"]
    assert row["closes_at"].startswith("2027-02-28")


def test_a_failed_reread_keeps_the_vacancy_and_is_tried_again(db: str) -> None:
    site_id = make_site()
    run_at(site_id, 0)
    before = vacancies(site_id)["101"]
    pages = fixture_pages("simple_html")
    del pages[job_url(101)]  # the job page now answers 404

    run, requested = run_at(site_id, 8, RecordedFetcher(pages))

    row = vacancies(site_id)["101"]
    assert job_url(101) in requested
    assert run["outcome"] == "results"
    assert row["detail_state"] == "full"
    assert row["description"] == before["description"]
    assert row["detail_fetched_at"] == before["detail_fetched_at"] == day(0)
    assert row["change_seq"] == before["change_seq"]
    assert run_at(site_id, 9)[1] == [job_url(105), job_url(101)]


def test_a_budget_that_ends_during_the_rereads_is_not_partial(db: str) -> None:
    site_id = make_site()
    run_at(site_id, 0)
    # Three list pages, job 105 and two re-reads.
    recipe = fixture_recipe("simple_html").model_copy(update={"limits": Limits(max_requests=6)})
    version = save_recipe(site_id, recipe, RecipeOrigin.HAND)["version"]
    decide_recipe(site_id, version, True, OWNER)

    run, requested = run_at(site_id, 8)

    assert (run["outcome"], run["reason"]) == ("results", "none")
    assert requested == [job_url(n) for n in (105, 101, 102)]
    assert [read_times(site_id)[str(n)] for n in FULL] == [day(8), day(8), day(0), day(0)]


def test_a_job_not_seen_in_the_run_is_not_read_again(db: str) -> None:
    site_id = make_site()
    run_at(site_id, 0)
    pages = fixture_pages("simple_html")
    for url in LIST_URLS:
        replace_page(pages, url, "5 jobs", "4 jobs")
    row = (
        '<tr class="job-row"><td><a class="job-link" href="/job/104">Research Assistant Machine Learning</a>'
        '</td><td class="location">Remote</td></tr>'
    )
    replace_page(pages, LIST_URLS[1], row, "")

    run, requested = run_at(site_id, 8, RecordedFetcher(pages))

    assert run["outcome"] == "results"
    assert requested == [job_url(n) for n in (105, 101, 102, 103)]
    assert read_times(site_id)["104"] == day(0)
