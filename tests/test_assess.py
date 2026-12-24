"""Site assessment (T-405): every page here is hand-made and invented. No test uses the network."""

import functools
import socket
from pathlib import Path

import httpx
import pytest

import src.assess
from src.assess import Assessment, assess_page, assess_site
from src.config import reset_settings_cache
from src.fetch import FetchError, FetchResult, LiveFetcher
from src.models import Reason, SiteState
from src.robots import save_cached
from src.sites import create_site, get_site

PAGES = Path(__file__).resolve().parent.parent / "data" / "fixtures" / "assess"
HOST = "careers.example.test"
URL = f"https://{HOST}/jobs"


def public_address(host: str, port: int, **_kwargs: object) -> list[tuple]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def page(body: str, url: str = URL, content_type: str = "text/html") -> FetchResult:
    return FetchResult(url=url, status=200, content_type=content_type, text=body, bytes_read=len(body))


def fixture(name: str) -> FetchResult:
    return page((PAGES / name).read_text(encoding="utf-8"))


def assess(result: FetchResult, robots_body: str = "") -> Assessment:
    return assess_page(URL, result, None, [HOST], robots_body)


def failed(reason: Reason, detail: str = "detail", status: int | None = None) -> Assessment:
    return assess_page(URL, None, FetchError(reason, detail, status), [HOST])


class StubFetcher:
    budget = None

    def __init__(self, answer: FetchResult | FetchError):
        self.answer = answer
        self.requested: list[str] = []

    def get(self, url: str, accept: str = "html") -> FetchResult:
        self.requested.append(url)
        if isinstance(self.answer, FetchError):
            raise self.answer
        return self.answer


def test_list_page_is_supported() -> None:
    result = assess(fixture("list.html"))
    assert result.reachable and result.allowed and result.supported
    assert result.reason is None
    assert result.job_links == 10
    assert result.sample_job_url == f"https://{HOST}/jobs/101"
    assert not result.structured_data and not result.needs_login and not result.needs_browser


def test_platform_is_named() -> None:
    body = '<a href="https://boards.greenhouse.io/example">Our board</a>'
    assert assess(page(body)).platform == "greenhouse"


def test_job_posting_block_is_structured_data() -> None:
    result = assess(fixture("posting.html"))
    assert result.structured_data and result.supported and not result.needs_browser


def test_login_page_is_not_supported() -> None:
    result = assess(fixture("login.html"))
    assert result.needs_login and not result.supported
    assert result.reason == "The page needs a login."


def test_password_field_beside_job_links_is_no_login_page() -> None:
    result = assess(page('<input type="password"><a href="/job/1">One</a>'))
    assert result.supported and not result.needs_login


def test_empty_app_page_needs_a_browser() -> None:
    result = assess(fixture("app_shell.html"))
    assert result.needs_browser and not result.supported
    assert "browser" in result.reason


def test_short_page_without_a_script_does_not_need_a_browser() -> None:
    assert assess(page("<p>No openings.</p>")).supported


@pytest.mark.parametrize("content_type", ["application/json", "application/ld+json"])
def test_json_page_never_needs_a_browser(content_type: str) -> None:
    result = assess(page('{"html": "<script></script>"}', content_type=content_type))
    assert not result.needs_browser and result.supported


@pytest.mark.parametrize(
    ("reason", "detail", "status", "sentence"),
    [
        (
            Reason.ROBOTS_DISALLOWED,
            "robots.txt does not allow this path",
            None,
            "The site's robots.txt does not allow automated reading of this page.",
        ),
        (Reason.BLOCKED, "status 401", 401, "The page needs a login."),
        (Reason.BLOCKED, "status 403", 403, "The site refuses automated readers."),
        (Reason.BLOCKED, "status 451", 451, "The site refuses automated readers."),
        (
            Reason.VALIDATION_FAILED,
            "redirect to a host that is not allowed: jobs.example.test",
            302,
            "The page redirects to jobs.example.test. Approve that host and try again.",
        ),
        (
            Reason.VALIDATION_FAILED,
            "too many redirects",
            302,
            "The page could not be read (validation_failed).",
        ),
        (Reason.TIMED_OUT, "slow", None, "The page could not be read (timed_out)."),
        (Reason.SITE_ERROR, "status 500", 500, "The page could not be read (site_error)."),
    ],
)
def test_failed_fetch(reason: Reason, detail: str, status: int | None, sentence: str) -> None:
    result = failed(reason, detail, status)
    assert result.reason == sentence
    assert not result.supported and not result.reachable
    assert result.allowed == (reason != Reason.ROBOTS_DISALLOWED)
    assert result.needs_login == (status == 401)
    assert result.redirect_host == ("jobs.example.test" if "not allowed: " in detail else None)


def test_sitemap_lines_are_recorded_at_most_five() -> None:
    robots = (
        f"User-agent: *\nDisallow:\nSitemap: https://{HOST}/a.xml\nsitemap:https://{HOST}/b.xml # two\n"
    )
    assert assess(fixture("list.html"), robots).sitemaps == [f"https://{HOST}/a.xml", f"https://{HOST}/b.xml"]
    many = "".join(f"Sitemap: https://{HOST}/{n}.xml\n" for n in range(9))
    assert len(assess(fixture("list.html"), many).sitemaps) == 5


def test_which_links_count() -> None:
    body = """
      <a href="https://other.example.test/jobs/1">another host</a>
      <a href="/jobs?page=2">next page</a> <a href="/jobs/">same path</a>
      <a href="mailto:jobs@example.test">mail</a> <a href="http://[">broken</a> <a>none</a>
      <a href="/about?topic=jobs">word in the query only</a>
      <a href="/Stelle/7#apply">counted</a> <a href="/Stelle/7">the same again</a>
      <a href="vacancies/8">counted too</a>
    """
    result = assess(page(body))
    assert result.job_links == 2
    assert result.sample_job_url == f"https://{HOST}/Stelle/7"


@pytest.fixture
def site_id(db: str) -> int:
    return create_site(URL, "Example Works", [])


def stored(site_id: int) -> tuple[str, str | None, dict]:
    row = get_site(site_id)
    return row["state"], row["state_reason"], row["assessment"]


def test_good_site_stays_registered(site_id: int) -> None:
    save_cached(HOST, 200, f"Sitemap: https://{HOST}/a.xml\n")
    fetcher = StubFetcher(fixture("list.html"))
    assessment, fetched = assess_site(site_id, fetcher)
    state, reason, saved = stored(site_id)
    assert (state, reason) == (SiteState.REGISTERED, None)
    assert saved == assessment.model_dump()
    assert saved["supported"] is True and saved["sitemaps"] == [f"https://{HOST}/a.xml"]
    assert fetched == fetcher.answer
    assert fetcher.requested == [URL]


def test_login_page_makes_the_site_unsupported(site_id: int) -> None:
    fetcher = StubFetcher(fixture("login.html"))
    assess_site(site_id, fetcher)
    state, reason, saved = stored(site_id)
    assert (state, reason) == (SiteState.UNSUPPORTED, "The page needs a login.")
    assert saved["needs_login"] is True
    assert fetcher.requested == [URL]


def test_redirect_to_another_host_stays_registered(site_id: int) -> None:
    detail = "redirect to a host that is not allowed: jobs.example.test"
    error = FetchError(Reason.VALIDATION_FAILED, detail, 302)
    fetcher = StubFetcher(error)
    _assessment, fetched = assess_site(site_id, fetcher)
    state, reason, saved = stored(site_id)
    assert state == SiteState.REGISTERED
    assert reason == "The page redirects to jobs.example.test. Approve that host and try again."
    assert saved["redirect_host"] == "jobs.example.test"
    assert fetched is None
    assert fetcher.requested == [URL]


def test_unknown_site_is_refused(db: str) -> None:
    with pytest.raises(ValueError, match="site not found"):
        assess_site(999, StubFetcher(page("")))


@pytest.mark.parametrize(
    ("location", "redirect_host"), [("/en/jobs", None), ("https://jobs.example.test/", "jobs.example.test")]
)
def test_own_fetcher_has_room_for_a_redirect(
    site_id: int, monkeypatch: pytest.MonkeyPatch, location: str, redirect_host: str | None
) -> None:
    """The fetcher ``assess_site`` builds must get past robots.txt and a redirect. Nothing is sent."""

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if request.url.path == "/jobs":
            return httpx.Response(301, headers={"Location": location})
        return httpx.Response(200, headers={"Content-Type": "text/html"}, content=b'<a href="/job/1">A</a>')

    monkeypatch.setenv("SCRAPER_CONTACT", "test@example.test")
    reset_settings_cache()
    offline = functools.partial(
        LiveFetcher,
        transport=httpx.MockTransport(answer),
        resolver=public_address,
        sleep=lambda seconds: None,
    )
    monkeypatch.setattr(src.assess, "LiveFetcher", offline)
    assessment, _page = assess_site(site_id)
    assert assessment.redirect_host == redirect_host
    assert assessment.supported == (redirect_host is None)
