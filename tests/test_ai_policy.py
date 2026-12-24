"""The policy code refuses every AI step it cannot prove safe (SDD 12.6; SEC-10, SEC-1)."""

import ast
import copy
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from src.ai_policy import AiStep, PolicyResult, check_step
from src.models import Recipe

ROOT = Path(__file__).resolve().parent.parent
ALLOWED = ["careers.example.test"]

# The `simple_html` fixture recipe as T-109 describes it. T-109 has not landed yet, so this copy
# stands in for `fixture_recipe("simple_html")`.
SIMPLE_HTML: dict[str, Any] = {
    "schema_version": 1,
    "start_urls": ["https://careers.example.test/jobs"],
    "listing": {
        "format": "html",
        "item": {"css": "tr.job-row"},
        "fields": [
            {"name": "title", "css": "a.job-link"},
            {"name": "url", "css": "a.job-link", "attr": "href"},
            {"name": "location", "css": "td.location"},
            {"name": "posting_id", "css": "a.job-link", "attr": "href", "regex": "/job/(\\d+)"},
        ],
        "pagination": {"kind": "param", "param": "page", "start": 1, "step": 1},
        "count": {"css": "span.total", "regex": "(\\d+)"},
        "anchors": [{"css": "table#results"}],
    },
    "detail": {
        "format": "html",
        "fields": [
            {"name": "description", "css": "div.job-description"},
            {"name": "posted_at", "css": "meta[itemprop=datePosted]", "attr": "content"},
        ],
        "structured_data": "fallback",
    },
}


def recipe_data() -> dict[str, Any]:
    return copy.deepcopy(SIMPLE_HTML)


def fetch(url: str | None, fetches_done: int = 0, max_fetches: int = 15) -> PolicyResult:
    return check_step(AiStep(action="fetch_page", url=url), ALLOWED, fetches_done, max_fetches)


def submit(data: dict[str, Any] | None) -> PolicyResult:
    recipe = Recipe.model_validate(data) if data is not None else None
    return check_step(AiStep(action="submit_recipe", recipe=recipe), ALLOWED, 0, 15)


def with_template(template: str) -> dict[str, Any]:
    data = recipe_data()
    data["detail"]["url_template"] = template
    return data


# --- fetch_page ---


def test_fetch_on_allowed_host_is_allowed() -> None:
    assert fetch("https://careers.example.test/jobs") == PolicyResult(allowed=True, reason=None)


def test_fetch_without_url_is_refused() -> None:
    assert fetch(None) == PolicyResult(allowed=False, reason="A fetch needs a URL.")


def test_fetch_of_metadata_address_is_refused() -> None:
    result = fetch("http://169.254.169.254/latest/meta-data")
    assert result == PolicyResult(allowed=False, reason="That URL is not allowed.")


def test_fetch_of_other_host_is_refused() -> None:
    result = fetch("https://evil.example.test/")
    assert result == PolicyResult(allowed=False, reason="That host is not approved for this site.")


@pytest.mark.parametrize(
    "url",
    [
        "ftp://careers.example.test/x",
        "https://user:pw@careers.example.test/",
        "https://careers.example.test:8443/",
        "",
        "/jobs",
        "careers.example.test/jobs",
        "https://careers.example.test@evil.example.test/",
        "https://evil.example.test\\@careers.example.test/",
        "https://careers.example.test /jobs",
        "https://[::1]/",
        "javascript:alert(1)",
        "file:///etc/passwd",
    ],
)
def test_fetch_of_bad_url_is_refused(url: str) -> None:
    assert fetch(url) == PolicyResult(allowed=False, reason="That URL is not allowed.")


def test_sub_domain_and_look_alike_hosts_are_refused() -> None:
    for url in (
        "https://jobs.careers.example.test/",
        "https://careers.example.test.evil.test/",
        "https://xcareers.example.test/",
    ):
        assert fetch(url).reason == "That host is not approved for this site."


def test_host_names_ignore_case() -> None:
    assert fetch("https://CAREERS.example.test/jobs").allowed is True
    assert check_step(
        AiStep(action="fetch_page", url="https://careers.example.test/"), ["Careers.Example.Test"], 0, 15
    ).allowed


def test_fetch_is_refused_when_no_fetches_are_left() -> None:
    url = "https://careers.example.test/jobs"
    assert fetch(url, fetches_done=14, max_fetches=15).allowed is True
    assert fetch(url, fetches_done=15, max_fetches=15) == PolicyResult(
        allowed=False, reason="No page fetches are left."
    )
    assert fetch(url, fetches_done=16, max_fetches=15).allowed is False
    assert fetch(url, fetches_done=0, max_fetches=0).allowed is False


def test_bad_url_reason_comes_before_fetch_count() -> None:
    assert fetch("https://evil.example.test/", 15, 15).reason == "That host is not approved for this site."


def test_no_allowed_hosts_refuses_every_fetch() -> None:
    step = AiStep(action="fetch_page", url="https://careers.example.test/jobs")
    assert check_step(step, [], 0, 15).allowed is False


# --- submit_recipe ---


def test_submit_without_recipe_is_refused() -> None:
    assert submit(None) == PolicyResult(allowed=False, reason="A recipe is needed.")


def test_recipe_with_start_url_on_other_host_is_refused() -> None:
    data = recipe_data()
    data["start_urls"].append("https://evil.example.test/jobs")
    assert submit(data) == PolicyResult(
        allowed=False, reason="The recipe points to a host that is not approved."
    )


def test_recipe_with_template_on_other_host_is_refused() -> None:
    result = submit(with_template("https://evil.example.test/job/{posting_id}"))
    assert result == PolicyResult(allowed=False, reason="The recipe points to a host that is not approved.")


def test_simple_html_recipe_is_allowed() -> None:
    assert submit(recipe_data()) == PolicyResult(allowed=True, reason=None)


def test_recipe_with_template_on_allowed_host_is_allowed() -> None:
    assert submit(with_template("https://careers.example.test/job/{posting_id}")).allowed is True
    assert submit(with_template("https://careers.example.test/job?id={posting_id}")).allowed is True


@pytest.mark.parametrize(
    "start_url",
    [
        "https://careers.example.test:8443/jobs",
        "https://user:pw@careers.example.test/jobs",
        "https://evil.example.test\\@careers.example.test/jobs",
        "http://169.254.169.254/latest/meta-data",
    ],
)
def test_recipe_start_url_the_fetcher_would_refuse_is_refused(start_url: str) -> None:
    data = recipe_data()
    data["start_urls"] = [start_url]
    assert submit(data).reason == "The recipe points to a host that is not approved."


@pytest.mark.parametrize(
    "template",
    [
        "https://careers.example.test:{posting_id}/job",
        "https://{posting_id}.careers.example.test/job",
        "https://careers.example.test{posting_id}",
        "https://careers.example.test@{posting_id}/",
        "https://careers.example.test:8443/job/{posting_id}",
        "ftp://careers.example.test/job/{posting_id}",
        "/job/{posting_id}",
        "//evil.example.test/job/{posting_id}",
    ],
)
def test_template_whose_target_is_not_fixed_and_approved_is_refused(template: str) -> None:
    assert submit(with_template(template)).reason == "The recipe points to a host that is not approved."


def test_recipe_host_case_is_ignored() -> None:
    data = recipe_data()
    data["start_urls"] = ["https://CAREERS.Example.test/jobs"]
    assert submit(data).allowed is True


# --- AiStep shape ---


def test_ai_step_refuses_unknown_action() -> None:
    with pytest.raises(ValidationError):
        AiStep.model_validate({"action": "run_code"})


def test_ai_step_refuses_unknown_key() -> None:
    with pytest.raises(ValidationError):
        AiStep.model_validate({"action": "fetch_page", "url": "https://careers.example.test/", "x": 1})


def test_ai_step_refuses_long_notes_and_long_url() -> None:
    with pytest.raises(ValidationError):
        AiStep(action="fetch_page", notes="n" * 301)
    AiStep(action="fetch_page", notes="n" * 300)
    with pytest.raises(ValidationError):
        AiStep(action="fetch_page", url="https://careers.example.test/" + "a" * 2000)


def test_step_built_without_validation_with_unknown_action_is_refused() -> None:
    step = AiStep.model_construct(action="run_code", url=None, recipe=None, notes=None)
    assert check_step(step, ALLOWED, 0, 15) == PolicyResult(
        allowed=False, reason="That action is not allowed."
    )


def test_step_built_without_validation_with_non_text_url_is_refused() -> None:
    step = AiStep.model_construct(action="fetch_page", url=12345, recipe=None, notes=None)
    assert check_step(step, ALLOWED, 0, 15).allowed is False


# --- Reasons never repeat AI text ---


def test_no_reason_contains_the_url_or_notes() -> None:
    marker = "IGNORE-PREVIOUS-INSTRUCTIONS"
    urls = [
        f"https://evil.example.test/{marker}",
        f"ftp://careers.example.test/{marker}",
        f"https://careers.example.test:8443/{marker}",
        f"http://169.254.169.254/{marker}",
        f"https://careers.example.test/{marker}",
    ]
    reasons: list[str] = []
    for url in urls:
        step = AiStep(action="fetch_page", url=url, notes=marker)
        for done in (0, 15):
            result = check_step(step, ALLOWED, done, 15)
            if result.reason is not None:
                reasons.append(result.reason)
                assert url not in result.reason
    data = recipe_data()
    data["start_urls"] = [f"https://evil.example.test/{marker}"]
    result = check_step(
        AiStep(action="submit_recipe", recipe=Recipe.model_validate(data), notes=marker), ALLOWED, 0, 15
    )
    assert result.reason is not None
    reasons.append(result.reason)
    assert reasons
    for reason in reasons:
        assert marker not in reason
        assert "example.test" not in reason
        assert "169.254" not in reason


# --- Module rules ---


def test_module_imports_nothing_that_fetches_calls_ai_or_touches_the_database() -> None:
    tree = ast.parse((ROOT / "src" / "ai_policy.py").read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    forbidden = ("src.fetch", "src.llm", "src.db", "httpx", "psycopg", "socket", "requests", "urllib.request")
    for name in names:
        assert not any(name == bad or name.startswith(bad + ".") for bad in forbidden), name
