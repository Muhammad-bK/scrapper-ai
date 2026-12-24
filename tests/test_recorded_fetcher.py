"""The recorded fetcher reads saved pages, and the fixture sites hold what later tests rely on (RCP-7)."""

import json
from urllib.parse import urlsplit

import pytest

from src.budget_run import RunBudget
from src.extract import extract_value, parse_document, select_items
from src.fetch import FetchError, RecordedFetcher
from src.models import Limits, Reason, recipe_hosts
from tests.fixture_sites import FIXTURES, fixture_fetcher, fixture_recipe

SITES = ["simple_html", "simple_json", "empty_site"]
BASE = "https://careers.example.test"
PAGE_1 = f"{BASE}/jobs?page=1"


def manifest(name: str) -> list[dict[str, str]]:
    return json.loads((FIXTURES / name / "pages.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", SITES)
def test_recipe_loads(name: str) -> None:
    recipe = fixture_recipe(name)
    assert all(host.endswith(".example.test") for host in recipe_hosts(recipe))


@pytest.mark.parametrize("name", SITES)
def test_every_recorded_url_uses_a_test_host(name: str) -> None:
    entries = manifest(name)
    assert entries
    for entry in entries:
        assert urlsplit(entry["url"]).hostname.endswith(".example.test"), entry["url"]


def test_a_known_page_is_returned() -> None:
    result = fixture_fetcher("simple_html").get(PAGE_1)
    assert result.status == 200
    assert result.url == PAGE_1
    assert result.content_type == "text/html"
    assert "job-row" in result.text
    assert result.bytes_read == len(result.text)


def test_an_unknown_url_is_structure_changed() -> None:
    with pytest.raises(FetchError) as caught:
        fixture_fetcher("simple_html").get(f"{BASE}/nothing")
    assert caught.value.reason is Reason.STRUCTURE_CHANGED
    assert caught.value.status == 404
    assert caught.value.detail == "not recorded"


def test_requested_urls_are_kept_in_order() -> None:
    fetcher = fixture_fetcher("simple_html")
    urls = [f"{BASE}/job/102", f"{BASE}/nothing", PAGE_1, PAGE_1]
    for url in urls:
        try:
            fetcher.get(url)
        except FetchError:
            pass
    assert fetcher.requested == urls


def test_the_second_request_is_over_a_budget_of_one() -> None:
    budget = RunBudget(Limits(max_requests=1))
    fetcher = fixture_fetcher("simple_html", budget)
    assert fetcher.budget is budget
    first = fetcher.get(PAGE_1)
    assert (budget.requests, budget.bytes) == (1, len(first.text))
    # The budget is checked first, so even an unknown URL reports the limit.
    with pytest.raises(FetchError) as caught:
        fetcher.get(f"{BASE}/nothing")
    assert caught.value.reason is Reason.LIMIT_REACHED
    assert budget.requests == 1


def test_a_budget_can_be_handed_over_later() -> None:
    fetcher = RecordedFetcher({PAGE_1: ("text/html", "<p>hi</p>")})
    assert fetcher.budget is None
    fetcher.budget = RunBudget(Limits())
    fetcher.get(PAGE_1)
    assert (fetcher.budget.requests, fetcher.budget.bytes) == (1, 9)


def test_simple_html_lists_five_jobs_over_three_pages() -> None:
    recipe = fixture_recipe("simple_html")
    fetcher = fixture_fetcher("simple_html")
    ids_by_page = []
    for number in (1, 2, 3):
        url = f"{BASE}/jobs?page={number}"
        doc = parse_document(fetcher.get(url).text, "html")
        assert doc.cssselect("table#results")
        assert doc.cssselect("span.total")[0].text == "5 jobs"
        [posting_id] = [f for f in recipe.listing.fields if f.name == "posting_id"]
        rows = select_items(doc, recipe.listing.item, "html")
        ids_by_page.append([extract_value(row, posting_id, "html", url) for row in rows])
    assert ids_by_page == [["101", "102", "103"], ["104", "105"], []]


def test_simple_html_detail_pages() -> None:
    recipe = fixture_recipe("simple_html")
    fetcher = fixture_fetcher("simple_html")
    for job_id in range(101, 106):
        url = f"{BASE}/job/{job_id}"
        doc = parse_document(fetcher.get(url).text, "html")
        values = {
            rule.name: extract_value(doc, rule, "html", url, rule.name) for rule in recipe.detail.fields
        }
        assert values["posted_at"] == f"2026-12-0{job_id % 10}"
        if job_id == 105:
            assert 30 <= len(values["description"]) <= 70
        else:
            assert len(values["description"]) >= 300
    posting = parse_document(fetcher.get(f"{BASE}/job/104").text, "html")
    data = json.loads(posting.cssselect('script[type="application/ld+json"]')[0].text)
    assert data["@type"] == "JobPosting"
    assert (data["employmentType"], data["validThrough"]) == ("PART_TIME", "2027-01-31")


def test_simple_json_pages() -> None:
    fetcher = fixture_fetcher("simple_json")
    sizes = []
    for offset in (0, 2, 4):
        data = json.loads(fetcher.get(f"https://api.example.test/jobs?offset={offset}", "json").text)
        assert data["total"] == 3
        sizes.append(len(data["jobs"]))
        for job in data["jobs"]:
            assert job["link"] == f"{BASE}/j/{job['id']}"
            assert len(job["text"]) >= 300
    assert sizes == [2, 1, 0]


def test_empty_site_has_no_job_row() -> None:
    recipe = fixture_recipe("empty_site")
    text = fixture_fetcher("empty_site").get(f"{BASE}/empty").text
    doc = parse_document(text, "html")
    assert doc.cssselect("div#careers")
    assert "No open positions right now" in text
    assert select_items(doc, recipe.listing.item, "html") == []
