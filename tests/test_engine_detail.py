"""The detail pass over the hand-written fixture sites and changed copies of them (T-115, SDD 7.2, 7.4)."""

from typing import Any

from src.budget_run import RunBudget
from src.engine import DetailResult, ListedJob, detail_pass, detail_url, list_pass
from src.fetch import RecordedFetcher
from src.models import Limits, Reason, Recipe
from tests.fixture_sites import FIXTURES, fixture_fetcher, fixture_recipe

JOB_BASE = "https://careers.example.test/job"


def listed_jobs(name: str) -> dict[str, ListedJob]:
    """The jobs the list pass finds on a fixture site, keyed by posting_id."""
    recipe = fixture_recipe(name)
    budget = RunBudget(recipe.limits, clock=lambda: 0.0)
    result = list_pass(recipe, fixture_fetcher(name, budget), budget)
    return {job.fields["posting_id"]: job for job in result.jobs}


def html_job(posting_id: str) -> ListedJob:
    return listed_jobs("simple_html")[posting_id]


def html_recipe(**detail: Any) -> Recipe:
    """The simple_html recipe with some detail settings changed."""
    data = fixture_recipe("simple_html").model_dump(exclude_none=True)
    data["detail"].update(detail)
    return Recipe.model_validate(data)


def job_page(posting_id: str) -> str:
    return (FIXTURES / "simple_html" / f"job_{posting_id}.html").read_text("utf-8")


def run(recipe: Recipe, job: ListedJob, fetcher: RecordedFetcher) -> DetailResult:
    budget = RunBudget(recipe.limits, clock=lambda: 0.0)
    fetcher.budget = budget
    return detail_pass(recipe, job, fetcher, budget)


# --- simple_html ---


def test_job_101_full_fields() -> None:
    job = html_job("101")
    result = run(fixture_recipe("simple_html"), job, fixture_fetcher("simple_html"))
    assert result.anchors_ok
    assert result.error_reason is None
    assert len(result.fields["description"]) >= 300
    assert result.fields["posted_at"] == "2026-12-01"
    for name in ("title", "location", "posting_id", "url"):
        assert result.fields[name] == job.fields[name]


def test_job_104_structured_fallback() -> None:
    result = run(html_recipe(structured_data="fallback"), html_job("104"), fixture_fetcher("simple_html"))
    assert result.fields["employment_type"] == "PART_TIME"
    assert result.fields["closes_at"] == "2027-01-31"
    assert result.fields["description"].startswith("Join a small research group at Example Orbit Labs")


def test_job_104_structured_off() -> None:
    result = run(html_recipe(structured_data="off"), html_job("104"), fixture_fetcher("simple_html"))
    assert "employment_type" not in result.fields
    assert "closes_at" not in result.fields


def test_job_104_structured_prefer_wins_over_list_title() -> None:
    job = html_job("104")
    body = job_page("104").replace(
        '"title": "Research Assistant Machine Learning"', '"title": "Research Assistant in Forecasting"'
    )
    fetcher = RecordedFetcher({f"{JOB_BASE}/104": ("text/html", body)})
    result = run(html_recipe(structured_data="prefer"), job, fetcher)
    assert job.fields["title"] == "Research Assistant Machine Learning"
    assert result.fields["title"] == "Research Assistant in Forecasting"


def test_structured_fallback_does_not_replace_a_rule_value() -> None:
    body = job_page("104").replace(
        '"validThrough": "2027-01-31"', '"validThrough": "2027-01-31", "datePosted": "2026-11-11"'
    )
    fetcher = RecordedFetcher({f"{JOB_BASE}/104": ("text/html", body)})
    assert run(html_recipe(), html_job("104"), fetcher).fields["posted_at"] == "2026-12-04"
    fetcher = RecordedFetcher({f"{JOB_BASE}/104": ("text/html", body)})
    assert run(html_recipe(structured_data="prefer"), html_job("104"), fetcher).fields["posted_at"] == (
        "2026-11-11"
    )


def test_job_105_short_description_is_returned_as_it_is() -> None:
    result = run(fixture_recipe("simple_html"), html_job("105"), fixture_fetcher("simple_html"))
    assert result.fields["description"] == "Keep our small Hamburg office running smoothly."
    assert len(result.fields["description"]) < 200
    assert result.error_reason is None


# --- simple_json ---


def test_simple_json_has_no_detail_and_makes_no_request() -> None:
    recipe = fixture_recipe("simple_json")
    assert recipe.detail is None
    job = next(iter(listed_jobs("simple_json").values()))
    fetcher = fixture_fetcher("simple_json")
    result = run(recipe, job, fetcher)
    assert result.fields == job.fields
    assert result.anchors_ok
    assert result.error_reason is None
    assert fetcher.requested == []


# --- other cases ---


def test_missing_detail_page_keeps_list_fields() -> None:
    job = html_job("101")
    result = run(fixture_recipe("simple_html"), job, RecordedFetcher({}))
    assert result.anchors_ok is False
    assert result.error_reason == Reason.STRUCTURE_CHANGED
    assert result.error_detail
    assert result.fields == job.fields


def test_unreadable_detail_page_is_a_structure_change() -> None:
    job = html_job("101")
    fetcher = RecordedFetcher({f"{JOB_BASE}/101": ("text/html", "  ")})
    result = run(fixture_recipe("simple_html"), job, fetcher)
    assert result.error_reason == Reason.STRUCTURE_CHANGED
    assert result.fields == job.fields


def test_missing_detail_anchor() -> None:
    job = html_job("101")
    recipe = html_recipe(anchors=[{"css": "div.job-description"}, {"css": "section#apply"}])
    result = run(recipe, job, fixture_fetcher("simple_html"))
    assert result.anchors_ok is False
    assert result.error_reason == Reason.STRUCTURE_CHANGED
    assert result.fields == job.fields


def test_present_detail_anchor() -> None:
    recipe = html_recipe(anchors=[{"css": "div.job-description"}])
    result = run(recipe, html_job("101"), fixture_fetcher("simple_html"))
    assert result.anchors_ok is True
    assert "description" in result.fields


def test_exhausted_budget_makes_no_request() -> None:
    job = html_job("101")
    budget = RunBudget(Limits(max_requests=1), clock=lambda: 0.0)
    budget.charge(10)
    fetcher = fixture_fetcher("simple_html", budget)
    result = detail_pass(fixture_recipe("simple_html"), job, fetcher, budget)
    assert result.error_reason == Reason.LIMIT_REACHED
    assert result.fields == job.fields
    assert fetcher.requested == []


def test_url_template_is_used() -> None:
    job = html_job("101").model_copy(deep=True)
    job.fields["url"] = "https://careers.example.test/somewhere/else"
    recipe = html_recipe(url_template=f"{JOB_BASE}/{{posting_id}}")
    fetcher = fixture_fetcher("simple_html")
    result = run(recipe, job, fetcher)
    assert fetcher.requested == [f"{JOB_BASE}/101"]
    assert result.fields["posted_at"] == "2026-12-01"


def test_detail_url_encodes_the_posting_id() -> None:
    recipe = html_recipe(url_template=f"{JOB_BASE}/{{posting_id}}")
    fields = {"title": "T", "url": "https://x.example.test/j", "posting_id": "a b/7"}
    job = ListedJob(fields=fields, page_url="")
    assert detail_url(recipe, job) == f"{JOB_BASE}/a%20b%2F7"


def test_detail_url_without_template_is_the_job_url() -> None:
    job = html_job("103")
    assert detail_url(fixture_recipe("simple_html"), job) == f"{JOB_BASE}/103"


def test_main_text_description() -> None:
    sentence = "The night shift team rebuilds the oven scheduler every winter before the holiday rush begins."
    paragraphs = "".join(
        f"<p>Paragraph {n} of the role. {sentence} We keep notes short, test every change, and share the "
        f"results with the whole bakery network so that everyone learns from each release.</p>"
        for n in range(6)
    )
    body = (
        "<!DOCTYPE html><html><head><title>Oven Scheduler Engineer</title></head><body>"
        '<nav><a href="/">Home</a> <a href="/jobs">Jobs</a></nav>'
        f"<article><h1>Oven Scheduler Engineer</h1>{paragraphs}</article>"
        "<footer>Example Orbit Labs</footer></body></html>"
    )
    recipe = html_recipe(fields=[{"name": "description", "main_text": True}])
    result = run(recipe, html_job("101"), RecordedFetcher({f"{JOB_BASE}/101": ("text/html", body)}))
    assert sentence in result.fields["description"]
    assert len(result.fields["description"]) <= 50_000


def test_empty_detail_rule_keeps_list_location() -> None:
    job = html_job("101")
    recipe = html_recipe(fields=[{"name": "location", "css": "span.no-such-place"}])
    result = run(recipe, job, fixture_fetcher("simple_html"))
    assert result.fields["location"] == "Munich"
    assert result.error_reason is None
