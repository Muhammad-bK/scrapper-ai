"""Plain analysis: a recipe built with no AI, over hand-written sites (T-408, SDD 12.3)."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from src import plain_setup
from src.assess import Assessment, assess_page
from src.config import reset_settings_cache
from src.fetch import RecordedFetcher
from src.plain_setup import link_selector, platform_recipe, run_plain_setup, structured_list_recipe
from src.recipe_io import parse_recipe
from tests.fixture_sites import fixture_fetcher

BASE = "https://careers.example.test"
STRUCTURED_URL = "https://careers.structured.example.test/careers"
STRUCTURED_SITE = {"url": STRUCTURED_URL, "allowed_hosts": ["careers.structured.example.test"]}
SIMPLE_SITE = {"url": f"{BASE}/jobs?page=1", "allowed_hosts": ["careers.example.test"]}

TEMPLATE = """\
schema_version: 1
start_urls: ["{site_url}"]
listing:
  format: html
  item: {css: "li"}
  fields:
    - {name: title, css: "a"}
    - {name: url, css: "a", attr: href}
    - {name: location, css: "span"}
  pagination: {kind: none}
  anchors: [{css: "ul"}]
detail: {format: html, fields: [], structured_data: prefer}
limits: {max_pages: 50, max_requests: 800, max_megabytes: 100, max_seconds: 1800}
notes: "Template for {host}."
"""


@pytest.fixture(autouse=True)
def _min_description(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("SCRAPER_MIN_DESCRIPTION_CHARS", "200")
    reset_settings_cache()
    yield
    reset_settings_cache()


def run(site: dict, fixture: str, platform: str | None = None):
    """Assess the site's page as set-up does, then run plain analysis with a fresh fetcher."""
    page = fixture_fetcher(fixture).get(site["url"])
    assessment = assess_page(site["url"], page, None, site["allowed_hosts"])
    assessment.platform = platform
    fetcher = fixture_fetcher(fixture)
    return run_plain_setup(site, assessment, page, fetcher), fetcher


def template_folder(monkeypatch: pytest.MonkeyPatch, folder: Path, text: str) -> None:
    (folder / "acme.yaml").write_text(text, encoding="utf-8")
    monkeypatch.setattr(plain_setup, "PLATFORMS_DIR", folder)


def test_link_selector_uses_the_shared_folder() -> None:
    assert link_selector([f"{BASE}/jobs/{n}" for n in (1, 2, 3)]) == 'a[href*="/jobs/"]'


def test_link_selector_takes_the_longest_shared_folder() -> None:
    assert link_selector([f"{BASE}/de/jobs/{n}" for n in (1, 2, 3)]) == 'a[href*="/de/jobs/"]'


def test_link_selector_without_a_shared_folder() -> None:
    assert link_selector([f"{BASE}/jobs/1", f"{BASE}/stellen/2", f"{BASE}/position-3"]) is None
    assert link_selector([]) is None


def test_link_selector_needs_only_80_percent() -> None:
    links = [f"{BASE}/stellen/{n}" for n in range(9)] + [f"{BASE}/other/job"]
    assert link_selector(links) == 'a[href*="/stellen/"]'


@pytest.mark.parametrize("folder", ['jo"bs', "jo\\bs", "j" * 300])
def test_link_selector_refuses_a_folder_it_cannot_quote(folder: str) -> None:
    assert link_selector([f"{BASE}/{folder}/{n}" for n in (1, 2, 3)]) is None


def test_structured_list_recipe_is_a_valid_recipe() -> None:
    recipe = structured_list_recipe(f"{BASE}/careers", [f"{BASE}/jobs/1", f"{BASE}/jobs/2"])
    assert recipe is not None
    assert parse_recipe(recipe.model_dump(exclude_none=True)) == recipe
    assert recipe.listing.item.css == 'a[href*="/jobs/"]'
    assert recipe.detail is not None and recipe.detail.structured_data == "prefer"


def test_structured_list_recipe_without_a_shared_folder() -> None:
    assert structured_list_recipe(f"{BASE}/careers", [f"{BASE}/job-1"]) is None


def test_platform_recipe_without_a_template() -> None:
    assert platform_recipe(f"{BASE}/careers", None) is None
    assert platform_recipe(f"{BASE}/careers", "no-such-platform") is None


def test_platform_recipe_fills_both_placeholders(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    template_folder(monkeypatch, tmp_path, TEMPLATE)
    recipe = platform_recipe(f"{BASE}/careers", "acme")
    assert recipe is not None
    assert recipe.start_urls == [f"{BASE}/careers"]
    assert recipe.notes == "Template for careers.example.test."


def test_structured_site_gets_a_recipe() -> None:
    result, fetcher = run(STRUCTURED_SITE, "structured_site")
    assert result is not None
    recipe, report, pages = result
    assert recipe.listing.item.css == 'a[href*="/jobs/"]'
    assert report.passed and not report.unproven
    assert report.full_descriptions == 3
    urls = [url for url, _, _ in pages]
    assert urls == fetcher.requested
    assert urls[0] == STRUCTURED_URL
    assert len(urls) == len(set(urls)) == 4


def test_the_template_is_tried_first(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    template_folder(monkeypatch, tmp_path, TEMPLATE)
    result, fetcher = run(STRUCTURED_SITE, "structured_site", platform="acme")
    assert result is not None
    assert result[0].listing.item.css == "li"
    assert len(fetcher.requested) == 4


def test_a_failing_template_is_followed_by_the_structured_list(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    broken = TEMPLATE.replace('anchors: [{css: "ul"}]', 'anchors: [{css: "ol"}]')
    template_folder(monkeypatch, tmp_path, broken)
    result, fetcher = run(STRUCTURED_SITE, "structured_site", platform="acme")
    assert result is not None
    recipe, _, pages = result
    assert recipe.listing.item.css == 'a[href*="/jobs/"]'
    assert len(pages) == 4  # only what the passing checks read
    assert len(fetcher.requested) == 5


def test_simple_html_has_no_structured_data() -> None:
    result, fetcher = run(SIMPLE_SITE, "simple_html")
    assert result is None
    assert f"{BASE}/job/101" in fetcher.requested  # the candidate was tried


def test_nothing_to_try_makes_no_request() -> None:
    fetcher = RecordedFetcher({})
    assert run_plain_setup(SIMPLE_SITE, Assessment(job_links=0), None, fetcher) is None
    page = fixture_fetcher("simple_html").get(SIMPLE_SITE["url"])
    assert run_plain_setup(SIMPLE_SITE, Assessment(job_links=0), page, fetcher) is None
    assert fetcher.requested == []
