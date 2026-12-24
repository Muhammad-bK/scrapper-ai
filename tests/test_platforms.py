import pytest

from src.platforms import PLATFORM_MARKS, detect_platform

PLATFORM_URLS = {
    "greenhouse": "https://boards.greenhouse.io/examplecorp",
    "lever": "https://jobs.lever.co/examplecorp",
    "workday": "https://examplecorp.wd3.myworkdayjobs.com/careers",
    "smartrecruiters": "https://jobs.smartrecruiters.com/ExampleCorp",
    "personio": "https://examplecorp.jobs.personio.de/",
    "ashby": "https://jobs.ashbyhq.com/examplecorp",
    "recruitee": "https://examplecorp.recruitee.com/",
    "successfactors": "https://career5.successfactors.eu/career?company=examplecorp",
    "softgarden": "https://examplecorp.softgarden.io/job/1",
    "teamtailor": "https://examplecorp.teamtailor.com/jobs",
    "workable": "https://apply.workable.com/examplecorp/",
    "bamboohr": "https://examplecorp.bamboohr.com/careers",
    "icims": "https://careers-examplecorp.icims.com/jobs",
    "taleo": "https://examplecorp.taleo.net/careersection/jobsearch.ftl",
    "join": "https://join.com/companies/examplecorp",
    "rexx": "https://examplecorp.rexx-systems.com/stellenangebote.html",
}

PLAIN_URL = "https://careers.example.test/jobs"


@pytest.mark.parametrize(("platform", "url"), PLATFORM_URLS.items())
def test_url_of_each_platform(platform: str, url: str) -> None:
    assert detect_platform(url) == platform


def test_every_platform_has_a_url_case() -> None:
    assert set(PLATFORM_URLS) == set(PLATFORM_MARKS)


def test_unknown_url_with_empty_page() -> None:
    assert detect_platform(PLAIN_URL, "") is None


def test_custom_url_with_embedded_board() -> None:
    page = '<script src="https://Boards.Greenhouse.io/embed/job_board/js?for=examplecorp"></script>'
    assert detect_platform(PLAIN_URL, page) == "greenhouse"


def test_url_case_does_not_matter() -> None:
    assert detect_platform("HTTPS://JOBS.LEVER.CO/ExampleCorp") == "lever"


def test_url_wins_over_page() -> None:
    assert detect_platform(PLATFORM_URLS["lever"], "boards.greenhouse.io") == "lever"


def test_table_order_decides_between_page_marks() -> None:
    assert detect_platform(PLAIN_URL, "jobs.lever.co boards.greenhouse.io") == "greenhouse"


def test_only_the_start_of_the_page_is_read() -> None:
    mark = "jobs.lever.co"
    assert detect_platform(PLAIN_URL, " " * (200_000 - len(mark)) + mark) == "lever"
    assert detect_platform(PLAIN_URL, " " * 200_000 + mark) is None


def test_marks_are_present_and_lower_case() -> None:
    for platform, marks in PLATFORM_MARKS.items():
        assert marks, platform
        assert all(mark == mark.lower() for mark in marks), platform
