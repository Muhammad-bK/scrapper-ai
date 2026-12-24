"""Recipe checks over the hand-written fixture sites and changed copies of their recipes (T-406, SDD 12.5)."""

from collections.abc import Callable, Iterator
from typing import Any

import lxml.html
import pytest

from src.config import reset_settings_cache
from src.fetch import RecordedFetcher
from src.models import Recipe
from src.validate import (
    Check,
    ValidationReport,
    failed_checks_text,
    validate_recipe,
)
from tests.fixture_sites import FIXTURES, fixture_fetcher, fixture_recipe

SITE = {"allowed_hosts": ["careers.example.test"]}
CHECK_NAMES = [
    "hosts", "list_page", "anchors", "items", "list_fields", "titles", "count", "pagination", "details",
]


@pytest.fixture(autouse=True)
def _min_description(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("SCRAPER_MIN_DESCRIPTION_CHARS", "200")
    reset_settings_cache()
    yield
    reset_settings_cache()


def changed(name: str, change: Callable[[dict[str, Any]], None]) -> Recipe:
    """A fixture recipe with one change applied to its data."""
    data = fixture_recipe(name).model_dump(exclude_none=True)
    change(data)
    return Recipe.model_validate(data)


def set_field(name: str, **rule: Any) -> Callable[[dict[str, Any]], None]:
    """Replace one listing field rule by name."""

    def change(data: dict[str, Any]) -> None:
        fields = data["listing"]["fields"]
        index = next(i for i, field in enumerate(fields) if field["name"] == name)
        fields[index] = {"name": name, **rule}

    return change


def check_site(recipe: Recipe, name: str = "checks") -> tuple[ValidationReport, RecordedFetcher]:
    fetcher = fixture_fetcher(name)
    return validate_recipe(recipe, SITE, fetcher), fetcher


def by_name(report: ValidationReport) -> dict[str, Check]:
    return {check.name: check for check in report.checks}


def failed(report: ValidationReport) -> set[str]:
    return {check.name for check in report.checks if not check.passed}


# --- the fixture sites as they are ---


def test_simple_html_passes() -> None:
    report, _ = check_site(fixture_recipe("simple_html"), "simple_html")
    assert report.passed, failed_checks_text(report)
    assert not report.unproven
    assert [check.name for check in report.checks] == CHECK_NAMES
    assert len(report.sample) == 5
    assert report.site_count == 5
    assert report.jobs_on_first_page == 3
    assert report.list_pages == 2
    assert report.full_descriptions == 4
    assert report.dropped == 0
    assert failed_checks_text(report) == ""


def test_simple_html_request_limits() -> None:
    report, fetcher = check_site(fixture_recipe("simple_html"), "simple_html")
    list_requests = [url for url in fetcher.requested if "/jobs" in url]
    detail_requests = [url for url in fetcher.requested if "/job/" in url]
    assert len(list_requests) <= 2
    assert len(detail_requests) <= 5
    assert len(fetcher.requested) == len(list_requests) + len(detail_requests)
    assert "https://careers.example.test/jobs?page=3" not in fetcher.requested


def test_sample_descriptions_are_cut() -> None:
    report, _ = check_site(fixture_recipe("simple_html"), "simple_html")
    descriptions = [job["description"] for job in report.sample if "description" in job]
    assert len(descriptions) == 5
    assert all(len(text) <= 500 for text in descriptions)
    assert report.sample[0]["posted_at"] == "2026-12-01"  # merged with the job page


def test_checks_site_baseline_passes() -> None:
    report, fetcher = check_site(fixture_recipe("checks"))
    assert report.passed, failed_checks_text(report)
    assert report.full_descriptions == 5
    assert len(fetcher.requested) == 7


def test_empty_site_is_unproven() -> None:
    report, _ = check_site(fixture_recipe("empty_site"), "empty_site")
    assert report.passed
    assert report.unproven
    assert report.sample == []
    details = by_name(report)
    for name in ("list_fields", "titles", "count", "pagination", "details"):
        assert details[name].passed
        assert details[name].detail.startswith("skipped:")


def test_empty_site_without_empty_marker_fails_items() -> None:
    recipe = changed("empty_site", lambda data: data["listing"].pop("empty_marker"))
    report, _ = check_site(recipe, "empty_site")
    assert not report.passed
    assert not report.unproven
    assert failed(report) == {"items"}


# --- one broken rule at a time ---


def test_missing_anchor_fails_anchors() -> None:
    recipe = changed("checks", lambda data: data["listing"].update(anchors=[{"css": "div#nowhere"}]))
    report, _ = check_site(recipe)
    assert not report.passed
    assert "anchors" in failed(report)
    assert not report.unproven


def test_item_selector_matching_nothing_fails_items() -> None:
    recipe = changed("checks", lambda data: data["listing"].update(item={"css": "li.opening"}))
    report, _ = check_site(recipe)
    assert failed(report) == {"items"}
    assert not report.unproven


def test_title_matching_whole_row_fails_titles() -> None:
    report, _ = check_site(changed("checks", set_field("title", css=":self")))
    assert "titles" in failed(report)
    assert "longer than 200" in by_name(report)["titles"].detail


def test_same_title_on_every_row_fails_titles() -> None:
    report, _ = check_site(changed("checks", set_field("title", css="a.apply")))
    assert failed(report) == {"titles"}
    assert "same" in by_name(report)["titles"].detail


def test_same_url_on_every_row_fails_list_fields() -> None:
    report, _ = check_site(changed("checks", set_field("url", css="a.apply", attr="href")))
    assert "list_fields" in failed(report)


def test_items_without_url_are_dropped() -> None:
    report, _ = check_site(changed("checks", set_field("url", css="a.missing", attr="href")))
    # Every item lacks a URL, so no job is left: items fails and list_fields cannot be judged.
    assert failed(report) == {"items"}
    assert report.dropped == 3  # the first page gave no new job, so no second page was read
    assert by_name(report)["list_fields"].detail.startswith("skipped:")


def test_count_smaller_than_first_page_fails_count() -> None:
    teams = {"css": "span.teams", "regex": r"(\d+)"}
    recipe = changed("checks", lambda data: data["listing"].update(count=teams))
    report, _ = check_site(recipe)
    assert failed(report) == {"count"}
    assert report.site_count == 2


def test_no_pagination_with_larger_count_fails_pagination() -> None:
    recipe = changed("checks", lambda data: data["listing"].update(pagination={"kind": "none"}))
    report, _ = check_site(recipe)
    assert failed(report) == {"pagination"}
    assert report.site_count == 5
    assert report.jobs_on_first_page == 3
    assert report.list_pages == 1


def test_short_teaser_fails_details() -> None:
    def teaser(data: dict[str, Any]) -> None:
        data["detail"]["fields"] = [{"name": "description", "css": "p.teaser"}]

    report, _ = check_site(changed("checks", teaser))
    assert failed(report) == {"details"}
    assert report.full_descriptions == 0


def test_start_url_on_other_host_fails_without_request() -> None:
    recipe = changed("checks", lambda data: data.update(start_urls=["https://elsewhere.example.test/jobs"]))
    report, fetcher = check_site(recipe)
    assert fetcher.requested == []
    assert not report.passed
    assert "hosts" in failed(report)
    assert report.list_pages == 0


def test_job_urls_on_other_host_fail_hosts_without_detail_requests() -> None:
    rule = {"css": "a.job-link", "attr": "href", "regex": r"(\d+)$", "template": "https://elsewhere.example.test/{value}"}
    report, fetcher = check_site(changed("checks", set_field("url", **rule)))
    assert "hosts" in failed(report)
    assert all("elsewhere" not in url for url in fetcher.requested)


def test_list_page_404_fails_list_page_and_skips_the_rest() -> None:
    def missing(data: dict[str, Any]) -> None:
        data["start_urls"] = ["https://careers.example.test/checks/missing"]
        data["listing"]["pagination"] = {"kind": "none"}

    report, fetcher = check_site(changed("checks", missing))
    assert failed(report) == {"list_page"}
    assert not report.passed
    details = by_name(report)
    assert "structure_changed" in details["list_page"].detail
    assert "404" in details["list_page"].detail
    for name in CHECK_NAMES[2:]:
        assert details[name].passed
        assert details[name].detail.startswith("skipped:")
    assert fetcher.requested == ["https://careers.example.test/checks/missing"]


# --- the text for the AI ---


def test_failed_checks_text_has_one_line_per_failure() -> None:
    def two_faults(data: dict[str, Any]) -> None:
        data["listing"]["pagination"] = {"kind": "none"}
        data["detail"]["fields"] = [{"name": "description", "css": "p.teaser"}]

    report, _ = check_site(changed("checks", two_faults))
    text = failed_checks_text(report)
    lines = text.splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("- pagination: ")
    assert lines[1].startswith("- details: ")


def test_failed_checks_text_is_capped() -> None:
    checks = [Check(name=f"check_{i}", passed=False, detail="x" * 300) for i in range(10)]
    report = ValidationReport(
        passed=False, unproven=False, checks=checks, sample=[], jobs_on_first_page=0,
        site_count=None, dropped=0, full_descriptions=0, list_pages=0,
    )
    assert len(failed_checks_text(report)) <= 1500


def page_texts() -> set[str]:
    """Every visible line of text on the fixture pages, 8 characters or longer."""
    texts: set[str] = set()
    for name in ("checks", "simple_html", "empty_site"):
        for path in (FIXTURES / name).glob("*.html"):
            doc = lxml.html.fromstring(path.read_bytes())
            for element in doc.iter():
                for piece in (element.text, element.tail):
                    text = " ".join((piece or "").split())
                    if len(text) >= 8:
                        texts.add(text)
    return texts


def test_no_detail_contains_page_text() -> None:
    recipes: list[tuple[Recipe, str]] = [
        (fixture_recipe("simple_html"), "simple_html"),
        (fixture_recipe("empty_site"), "empty_site"),
        (changed("empty_site", lambda data: data["listing"].pop("empty_marker")), "empty_site"),
        (fixture_recipe("checks"), "checks"),
        (changed("checks", set_field("title", css=":self")), "checks"),
        (changed("checks", set_field("title", css="a.apply")), "checks"),
        (changed("checks", set_field("url", css="a.apply", attr="href")), "checks"),
        (changed("checks", lambda data: data["listing"].update(anchors=[{"css": "div#nowhere"}])), "checks"),
        (changed("checks", lambda data: data["listing"].update(count={"css": "span.teams"})), "checks"),
        (changed("checks", lambda data: data["listing"].update(pagination={"kind": "none"})), "checks"),
    ]
    texts = page_texts()
    assert "Junior Bakery Software Tester" in texts
    for recipe, name in recipes:
        report, _ = check_site(recipe, name)
        for check in report.checks:
            for text in texts:
                assert text not in check.detail, (check.name, text)
