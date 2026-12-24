"""The list pass over the hand-written fixture sites and changed copies of them (T-114, SDD 7.1)."""

from src.budget_run import RunBudget
from src.engine import ListResult, list_pass, page_url_for
from src.fetch import RecordedFetcher
from src.models import Limits, Pagination, Reason, Recipe
from tests.fixture_sites import FIXTURES, fixture_fetcher, fixture_recipe

HTML_BASE = "https://careers.example.test/jobs"


def budget_for(recipe: Recipe) -> RunBudget:
    return RunBudget(recipe.limits, clock=lambda: 0.0)


def run(recipe: Recipe, fetcher: RecordedFetcher) -> ListResult:
    budget = budget_for(recipe)
    fetcher.budget = budget
    return list_pass(recipe, fetcher, budget)


def html_pages() -> dict[str, tuple[str, str]]:
    """The simple_html list pages, keyed by URL, ready to be changed by a test."""
    folder = FIXTURES / "simple_html"
    return {
        f"{HTML_BASE}?page={n}": ("text/html", (folder / f"list_{n}.html").read_text("utf-8"))
        for n in (1, 2, 3)
    }


def linked_page(n: int, next_href: str | None) -> tuple[str, str]:
    link = f'<a class="next" href="{next_href}">Next</a>' if next_href else ""
    body = f"""<html><body><table id="results">
<tr class="job-row"><td><a class="job-link" href="/job/{n}">Job number {n}</a></td>
<td class="location">Town {n}</td></tr></table>{link}</body></html>"""
    return "text/html", body


def next_link_recipe() -> Recipe:
    data = fixture_recipe("simple_html").model_dump(exclude_none=True)
    data["start_urls"] = ["https://careers.example.test/list"]
    data["listing"]["count"] = None
    data["listing"]["pagination"] = {"kind": "next_link", "next": {"css": "a.next", "attr": "href"}}
    return Recipe.model_validate(data)


# --- simple_html ---


def test_simple_html_reads_every_page() -> None:
    result = run(fixture_recipe("simple_html"), fixture_fetcher("simple_html"))
    assert len(result.jobs) == 5
    assert result.pages == 3
    assert result.site_count == 5
    assert result.anchors_ok
    assert result.stopped_by == "end"
    assert result.dropped == 0
    assert result.error_reason is None


def test_simple_html_first_job_fields() -> None:
    first = run(fixture_recipe("simple_html"), fixture_fetcher("simple_html")).jobs[0]
    assert first.fields["title"] == "Working Student Backend Development"
    assert first.fields["url"] == "https://careers.example.test/job/101"
    assert first.fields["location"] == "Munich"
    assert first.fields["posting_id"] == "101"
    assert first.page_url == f"{HTML_BASE}?page=1"


def test_simple_html_asks_for_pages_in_order() -> None:
    fetcher = fixture_fetcher("simple_html")
    run(fixture_recipe("simple_html"), fetcher)
    assert fetcher.requested == [f"{HTML_BASE}?page=1", f"{HTML_BASE}?page=2", f"{HTML_BASE}?page=3"]


def test_page_limit_ends_only_the_list_pass() -> None:
    recipe = fixture_recipe("simple_html").model_copy(update={"limits": Limits(max_pages=1)})
    budget = budget_for(recipe)
    fetcher = fixture_fetcher("simple_html", budget)
    result = list_pass(recipe, fetcher, budget)
    assert len(result.jobs) == 3
    assert result.pages == 1
    assert result.stopped_by == "limit"
    assert result.error_reason is None
    assert budget.exhausted() is None
    assert fetcher.requested == [f"{HTML_BASE}?page=1"]


def test_exhausted_budget_stops_before_any_page() -> None:
    recipe = fixture_recipe("simple_html")
    budget = RunBudget(Limits(max_requests=1), clock=lambda: 0.0)
    budget.charge(10)
    fetcher = fixture_fetcher("simple_html", budget)
    result = list_pass(recipe, fetcher, budget)
    assert result.jobs == []
    assert result.pages == 0
    assert result.stopped_by == "limit"
    assert fetcher.requested == []


# --- simple_json ---


def test_simple_json() -> None:
    result = run(fixture_recipe("simple_json"), fixture_fetcher("simple_json"))
    assert len(result.jobs) == 3
    assert result.site_count == 3
    assert result.pages == 3
    assert result.stopped_by == "end"
    assert result.anchors_ok
    for job in result.jobs:
        assert "<" not in job.fields["description"]
        assert job.fields["description"]
    assert result.jobs[0].fields["description"].startswith("Example Lantern Works runs a booking service")


# --- empty_site ---


def test_empty_site() -> None:
    result = run(fixture_recipe("empty_site"), fixture_fetcher("empty_site"))
    assert result.jobs == []
    assert result.anchors_ok
    assert result.empty_marker_seen
    assert result.stopped_by == "end"
    assert result.pages == 1
    assert result.site_count is None


# --- changed copies of simple_html ---


def test_missing_anchor_on_first_page() -> None:
    pages = html_pages()
    content_type, body = pages[f"{HTML_BASE}?page=1"]
    pages[f"{HTML_BASE}?page=1"] = (content_type, body.replace('<table id="results">', "<table>"))
    result = run(fixture_recipe("simple_html"), RecordedFetcher(pages))
    assert result.jobs == []
    assert result.anchors_ok is False
    assert result.stopped_by == "error"
    assert result.error_reason == Reason.STRUCTURE_CHANGED
    assert result.site_count is None


def test_missing_anchor_on_later_page_keeps_jobs() -> None:
    pages = html_pages()
    content_type, body = pages[f"{HTML_BASE}?page=2"]
    pages[f"{HTML_BASE}?page=2"] = (content_type, body.replace('<table id="results">', "<table>"))
    result = run(fixture_recipe("simple_html"), RecordedFetcher(pages))
    assert len(result.jobs) == 3
    assert result.anchors_ok is True
    assert result.stopped_by == "error"
    assert result.error_reason == Reason.STRUCTURE_CHANGED


def test_missing_later_page_keeps_jobs() -> None:
    pages = html_pages()
    del pages[f"{HTML_BASE}?page=2"]
    result = run(fixture_recipe("simple_html"), RecordedFetcher(pages))
    assert len(result.jobs) == 3
    assert result.pages == 1
    assert result.stopped_by == "error"
    assert result.error_reason == Reason.STRUCTURE_CHANGED
    assert result.error_status == 404
    assert result.error_detail


def test_missing_first_page_gives_no_jobs() -> None:
    pages = html_pages()
    del pages[f"{HTML_BASE}?page=1"]
    result = run(fixture_recipe("simple_html"), RecordedFetcher(pages))
    assert result.jobs == []
    assert result.pages == 0
    assert result.stopped_by == "error"
    assert result.error_status == 404


def test_unreadable_page_is_a_structure_change() -> None:
    pages = html_pages()
    pages[f"{HTML_BASE}?page=2"] = ("text/html", "   ")
    result = run(fixture_recipe("simple_html"), RecordedFetcher(pages))
    assert len(result.jobs) == 3
    assert result.pages == 2
    assert result.stopped_by == "error"
    assert result.error_reason == Reason.STRUCTURE_CHANGED
    assert result.error_status is None


def test_row_without_link_text_is_dropped() -> None:
    pages = html_pages()
    content_type, body = pages[f"{HTML_BASE}?page=1"]
    pages[f"{HTML_BASE}?page=1"] = (content_type, body.replace(">Senior Data Engineer<", "><"))
    result = run(fixture_recipe("simple_html"), RecordedFetcher(pages))
    assert result.dropped == 1
    assert len(result.jobs) == 4
    assert "https://careers.example.test/job/102" not in [job.fields["url"] for job in result.jobs]


def test_job_on_two_pages_appears_once() -> None:
    pages = html_pages()
    first_row = (
        '<tr class="job-row"><td><a class="job-link" href="/job/101">Working Student Backend Development'
        '</a></td><td class="location">Munich</td></tr>'
    )
    content_type, body = pages[f"{HTML_BASE}?page=2"]
    pages[f"{HTML_BASE}?page=2"] = (content_type, body.replace("<tbody>", "<tbody>" + first_row))
    result = run(fixture_recipe("simple_html"), RecordedFetcher(pages))
    urls = [job.fields["url"] for job in result.jobs]
    assert urls.count("https://careers.example.test/job/101") == 1
    assert len(result.jobs) == 5
    assert result.dropped == 0
    assert result.stopped_by == "end"


def test_two_jobs_sharing_one_url_are_both_kept() -> None:
    pages = html_pages()
    content_type, body = pages[f"{HTML_BASE}?page=1"]
    pages[f"{HTML_BASE}?page=1"] = (content_type, body.replace('href="/job/102"', 'href="/job/101"'))
    result = run(fixture_recipe("simple_html"), RecordedFetcher(pages))
    urls = [job.fields["url"] for job in result.jobs]
    assert urls.count("https://careers.example.test/job/101") == 2
    assert len(result.jobs) == 5


def test_param_pagination_stops_when_a_page_has_nothing_new() -> None:
    pages = html_pages()
    pages[f"{HTML_BASE}?page=3"] = pages[f"{HTML_BASE}?page=2"]  # a site that repeats its last page
    pages[f"{HTML_BASE}?page=4"] = pages[f"{HTML_BASE}?page=2"]
    fetcher = RecordedFetcher(pages)
    result = run(fixture_recipe("simple_html"), fetcher)
    assert len(result.jobs) == 5
    assert result.pages == 3
    assert result.stopped_by == "end"
    assert f"{HTML_BASE}?page=4" not in fetcher.requested


def test_next_link_reads_three_linked_pages() -> None:
    base = "https://careers.example.test"
    pages = {
        f"{base}/list": linked_page(1, "/list?p=2"),
        f"{base}/list?p=2": linked_page(2, f"{base}/list?p=3"),
        f"{base}/list?p=3": linked_page(3, None),
    }
    fetcher = RecordedFetcher(pages)
    result = run(next_link_recipe(), fetcher)
    assert [job.fields["title"] for job in result.jobs] == ["Job number 1", "Job number 2", "Job number 3"]
    assert result.pages == 3
    assert result.stopped_by == "end"
    assert fetcher.requested == [f"{base}/list", f"{base}/list?p=2", f"{base}/list?p=3"]
    assert result.jobs[1].page_url == f"{base}/list?p=2"


def test_next_link_back_to_first_page_does_not_loop() -> None:
    base = "https://careers.example.test"
    pages = {
        f"{base}/list": linked_page(1, "/list?p=2"),
        f"{base}/list?p=2": linked_page(2, "/list"),
    }
    fetcher = RecordedFetcher(pages)
    result = run(next_link_recipe(), fetcher)
    assert len(result.jobs) == 2
    assert result.pages == 2
    assert result.stopped_by == "end"
    assert fetcher.requested == [f"{base}/list", f"{base}/list?p=2"]


def test_pagination_none_reads_each_start_url_once() -> None:
    data = next_link_recipe().model_dump(exclude_none=True)
    data["start_urls"] = ["https://careers.example.test/a", "https://careers.example.test/b"]
    data["listing"]["pagination"] = {"kind": "none"}
    recipe = Recipe.model_validate(data)
    pages = {
        "https://careers.example.test/a": linked_page(1, "/list?p=2"),
        "https://careers.example.test/b": linked_page(2, None),
    }
    fetcher = RecordedFetcher(pages)
    result = run(recipe, fetcher)
    assert [job.fields["title"] for job in result.jobs] == ["Job number 1", "Job number 2"]
    assert result.pages == 2
    assert result.stopped_by == "end"
    assert fetcher.requested == ["https://careers.example.test/a", "https://careers.example.test/b"]


# --- page_url_for ---


def test_page_url_for_adds_the_parameter() -> None:
    pagination = Pagination(kind="param", param="page", start=1, step=1)
    assert page_url_for("https://a.example.test/jobs", pagination, 2) == "https://a.example.test/jobs?page=3"


def test_page_url_for_replaces_and_keeps_other_parameters() -> None:
    pagination = Pagination(kind="param", param="page", start=1, step=1)
    assert (
        page_url_for("https://a.example.test/jobs?q=x&page=1", pagination, 2)
        == "https://a.example.test/jobs?q=x&page=3"
    )


def test_page_url_for_uses_start_and_step() -> None:
    pagination = Pagination(kind="param", param="startrow", start=0, step=25)
    assert (
        page_url_for("https://a.example.test/s?startrow=0&sort=date", pagination, 3)
        == "https://a.example.test/s?startrow=75&sort=date"
    )
