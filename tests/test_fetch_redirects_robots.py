"""LiveFetcher: redirects and robots.txt (T-107). No network: a MockTransport and a fake resolver only."""

import socket
from collections.abc import Callable

import httpx
import pytest

from src.budget_run import RunBudget
from src.config import Settings
from src.fetch import FetchError, LiveFetcher
from src.models import Limits, Reason
from src.robots import load_cached
from tests.test_fetch_pacing import FakeCounter, get_only_transport, never_stopped, no_sleep

HOST = "careers.example.org"
OTHER_ALLOWED = "jobs.example.org"
PUBLIC_IP = "93.184.216.34"
CONTACT = "https://scraper.example.net/contact"
PAGE = "<p>Invented job: Pastry Engineer</p>"


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any attempt to resolve a name or open a socket fails the test."""

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a test tried to use the real network")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def fake_resolver(addresses: dict[str, str] | None = None) -> Callable[..., list[tuple]]:
    """Every host resolves to the public address, unless ``addresses`` names another one for it."""
    addresses = addresses or {}

    def resolve(host: str, port: int, type: int = 0) -> list[tuple]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (addresses.get(host, PUBLIC_IP), port))]

    return resolve


Answer = Callable[[], httpx.Response]


def page(body: str = PAGE) -> Answer:
    return lambda: httpx.Response(200, headers={"Content-Type": "text/html"}, content=body.encode())


def redirect(location: str | None, status: int = 301) -> Answer:
    headers = {"Location": location} if location is not None else {}
    return lambda: httpx.Response(status, headers=headers)


def robots(body: str) -> Answer:
    return lambda: httpx.Response(200, headers={"Content-Type": "text/plain"}, content=body.encode())


def status_only(status: int) -> Answer:
    return lambda: httpx.Response(status, headers={"Content-Type": "text/plain"})


class Sites:
    """A MockTransport handler that answers by (Host header, path) and records every request."""

    def __init__(self, routes: dict[tuple[str, str], Answer]):
        self.routes = routes
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.method == "GET"
        key = (request.headers["Host"], request.url.raw_path.decode())
        if key not in self.routes:
            return httpx.Response(404, headers={"Content-Type": "text/plain"})
        return self.routes[key]()

    def asked(self) -> list[tuple[str, str]]:
        return [(r.headers["Host"], r.url.raw_path.decode()) for r in self.requests]


class FakeRobotsCache:
    """In-memory ``robots_cache``. Records every load and save."""

    def __init__(self, rows: dict[str, tuple[int, str]] | None = None):
        self.rows = dict(rows or {})
        self.loads: list[str] = []
        self.saves: list[tuple[str, int, str]] = []

    def load(self, host: str) -> dict | None:
        self.loads.append(host)
        if host not in self.rows:
            return None
        status, body = self.rows[host]
        return {"host": host, "status": status, "body": body}

    def save(self, host: str, status: int, body: str) -> None:
        self.saves.append((host, status, body))
        self.rows[host] = (status, body)


def allow_all(*hosts: str) -> FakeRobotsCache:
    """A cache in which every given host has an empty robots.txt: everything is allowed."""
    return FakeRobotsCache({host: (200, "") for host in hosts})


def make_fetcher(
    sites: Sites | Callable[[httpx.Request], httpx.Response],
    robots_cache: FakeRobotsCache | None = None,
    *,
    allowed_hosts: list[str] | None = None,
    addresses: dict[str, str] | None = None,
    budget: RunBudget | None = None,
    use_default_cache: bool = False,
) -> LiveFetcher:
    extra = (
        {}
        if use_default_cache
        else {"robots_cache": robots_cache if robots_cache is not None else allow_all()}
    )
    return LiveFetcher(
        site_id=1,
        allowed_hosts=allowed_hosts if allowed_hosts is not None else [HOST, OTHER_ALLOWED],
        budget=budget if budget is not None else RunBudget(Limits(), clock=lambda: 0.0),
        settings=Settings(scraper_contact=CONTACT, scraper_max_response_bytes=10_000),
        resolver=fake_resolver(addresses),
        transport=get_only_transport(sites),
        sleep=no_sleep,
        clock=lambda: 0.0,
        stop_check=never_stopped,
        counter=FakeCounter(),
        **extra,
    )


def fetch_error(fetcher: LiveFetcher, url: str) -> FetchError:
    with pytest.raises(FetchError) as caught:
        fetcher.get(url)
    return caught.value


# --- redirects ----------------------------------------------------------------------------------


def test_301_on_the_same_host_returns_the_final_page_and_url() -> None:
    sites = Sites({(HOST, "/jobs"): redirect(f"https://{HOST}/careers"), (HOST, "/careers"): page()})
    result = make_fetcher(sites, allow_all(HOST)).get(f"https://{HOST}/jobs")
    assert result.text == PAGE
    assert result.status == 200
    assert result.url == f"https://{HOST}/careers"
    assert sites.asked() == [(HOST, "/jobs"), (HOST, "/careers")]
    assert all(r.url.host == PUBLIC_IP for r in sites.requests)


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_every_redirect_status_is_followed(status: int) -> None:
    sites = Sites({(HOST, "/a"): redirect(f"https://{HOST}/b", status), (HOST, "/b"): page()})
    assert make_fetcher(sites, allow_all(HOST)).get(f"https://{HOST}/a").url == f"https://{HOST}/b"


def test_redirect_to_another_allowed_host_is_followed() -> None:
    sites = Sites(
        {(HOST, "/jobs"): redirect(f"https://{OTHER_ALLOWED}/list"), (OTHER_ALLOWED, "/list"): page()}
    )
    result = make_fetcher(sites, allow_all(HOST, OTHER_ALLOWED)).get(f"https://{HOST}/jobs")
    assert result.url == f"https://{OTHER_ALLOWED}/list"
    assert sites.requests[1].extensions["sni_hostname"] == OTHER_ALLOWED


def test_302_to_a_host_that_is_not_allowed_is_refused_and_named() -> None:
    sites = Sites({(HOST, "/jobs"): redirect("https://elsewhere.example.com/jobs", 302)})
    error = fetch_error(make_fetcher(sites, allow_all(HOST)), f"https://{HOST}/jobs")
    assert error.reason == Reason.VALIDATION_FAILED
    assert error.detail == "redirect to a host that is not allowed: elsewhere.example.com"
    assert error.status == 302
    assert sites.asked() == [(HOST, "/jobs")]


def test_protocol_relative_redirect_to_another_host_is_refused() -> None:
    sites = Sites({(HOST, "/jobs"): redirect("//elsewhere.example.com/jobs")})
    error = fetch_error(make_fetcher(sites, allow_all(HOST)), f"https://{HOST}/jobs")
    assert error.reason == Reason.VALIDATION_FAILED
    assert "elsewhere.example.com" in error.detail
    assert len(sites.requests) == 1


@pytest.mark.parametrize(
    "location",
    [
        "http://169.254.169.254/",
        "http://169.254.169.254/latest/meta-data/",
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://2130706433/",
    ],
)
def test_redirect_to_an_ip_address_is_refused(location: str) -> None:
    sites = Sites({(HOST, "/jobs"): redirect(location, 302)})
    fetcher = make_fetcher(sites, allow_all(HOST), allowed_hosts=[HOST, "169.254.169.254", "127.0.0.1"])
    error = fetch_error(fetcher, f"https://{HOST}/jobs")
    assert error.reason == Reason.VALIDATION_FAILED
    assert len(sites.requests) == 1


def test_redirect_to_an_allowed_host_with_a_private_address_is_refused() -> None:
    sites = Sites(
        {(HOST, "/jobs"): redirect(f"http://{OTHER_ALLOWED}/admin"), (OTHER_ALLOWED, "/admin"): page()}
    )
    fetcher = make_fetcher(sites, allow_all(HOST, OTHER_ALLOWED), addresses={OTHER_ALLOWED: "10.0.0.5"})
    error = fetch_error(fetcher, f"https://{HOST}/jobs")
    assert error.reason == Reason.VALIDATION_FAILED
    assert sites.asked() == [(HOST, "/jobs")]
    assert all(r.url.host != "10.0.0.5" for r in sites.requests)


def test_redirect_to_a_bad_scheme_is_refused() -> None:
    sites = Sites({(HOST, "/jobs"): redirect("ftp://careers.example.org/jobs")})
    error = fetch_error(make_fetcher(sites, allow_all(HOST)), f"https://{HOST}/jobs")
    assert error.reason == Reason.VALIDATION_FAILED
    assert error.status == 301
    assert len(sites.requests) == 1


def test_a_loop_of_redirects_stops_after_five_hops() -> None:
    sites = Sites({(HOST, "/loop"): redirect(f"https://{HOST}/loop")})
    budget = RunBudget(Limits(), clock=lambda: 0.0)
    error = fetch_error(make_fetcher(sites, allow_all(HOST), budget=budget), f"https://{HOST}/loop")
    assert error.reason == Reason.VALIDATION_FAILED
    assert error.detail == "too many redirects"
    assert len(sites.requests) == 6  # the first request and five redirects followed
    assert budget.requests == 6


def test_five_redirects_are_still_followed() -> None:
    routes: dict[tuple[str, str], Answer] = {(HOST, f"/{n}"): redirect(f"/{n + 1}") for n in range(5)}
    routes[(HOST, "/5")] = page()
    sites = Sites(routes)
    assert make_fetcher(sites, allow_all(HOST)).get(f"https://{HOST}/0").url == f"https://{HOST}/5"
    assert len(sites.requests) == 6


def test_a_relative_location_is_resolved_against_the_current_url() -> None:
    sites = Sites({(HOST, "/careers/jobs"): redirect("/jobs2"), (HOST, "/jobs2"): page()})
    result = make_fetcher(sites, allow_all(HOST)).get(f"https://{HOST}/careers/jobs")
    assert result.url == f"https://{HOST}/jobs2"
    assert sites.asked() == [(HOST, "/careers/jobs"), (HOST, "/jobs2")]


def test_a_path_relative_location_is_resolved_too() -> None:
    sites = Sites({(HOST, "/careers/jobs"): redirect("open?page=2"), (HOST, "/careers/open?page=2"): page()})
    result = make_fetcher(sites, allow_all(HOST)).get(f"https://{HOST}/careers/jobs")
    assert result.url == f"https://{HOST}/careers/open?page=2"


def test_redirect_without_location_is_refused() -> None:
    sites = Sites({(HOST, "/jobs"): redirect(None, 302)})
    error = fetch_error(make_fetcher(sites, allow_all(HOST)), f"https://{HOST}/jobs")
    assert error.reason == Reason.VALIDATION_FAILED
    assert error.detail == "redirect without location"
    assert error.status == 302


def test_the_final_page_still_goes_through_the_status_table() -> None:
    sites = Sites({(HOST, "/jobs"): redirect("/gone"), (HOST, "/gone"): status_only(410)})
    error = fetch_error(make_fetcher(sites, allow_all(HOST)), f"https://{HOST}/jobs")
    assert (error.reason, error.status) == (Reason.STRUCTURE_CHANGED, 410)


def test_an_exhausted_budget_stops_a_redirect_chain() -> None:
    sites = Sites({(HOST, "/a"): redirect("/b"), (HOST, "/b"): redirect("/c"), (HOST, "/c"): page()})
    budget = RunBudget(Limits(max_requests=2), clock=lambda: 0.0)
    error = fetch_error(make_fetcher(sites, allow_all(HOST), budget=budget), f"https://{HOST}/a")
    assert error.reason == Reason.LIMIT_REACHED
    assert len(sites.requests) == 2


# --- robots.txt ---------------------------------------------------------------------------------


def test_disallowed_path_is_refused_and_the_page_is_never_requested() -> None:
    sites = Sites(
        {(HOST, "/robots.txt"): robots("User-agent: *\nDisallow: /jobs\n"), (HOST, "/jobs"): page()}
    )
    cache = FakeRobotsCache()
    error = fetch_error(make_fetcher(sites, cache), f"https://{HOST}/jobs")
    assert error.reason == Reason.ROBOTS_DISALLOWED
    assert error.detail == "robots.txt does not allow this path"
    assert sites.asked() == [(HOST, "/robots.txt")]
    assert cache.saves == [(HOST, 200, "User-agent: *\nDisallow: /jobs\n")]


def test_a_path_robots_txt_allows_is_fetched() -> None:
    sites = Sites(
        {(HOST, "/robots.txt"): robots("User-agent: *\nDisallow: /admin\n"), (HOST, "/jobs"): page()}
    )
    result = make_fetcher(sites, FakeRobotsCache()).get(f"https://{HOST}/jobs")
    assert result.text == PAGE
    assert sites.asked() == [(HOST, "/robots.txt"), (HOST, "/jobs")]


def test_robots_txt_404_allows_the_page_and_is_recorded_as_404() -> None:
    sites = Sites({(HOST, "/robots.txt"): status_only(404), (HOST, "/jobs"): page()})
    cache = FakeRobotsCache()
    assert make_fetcher(sites, cache).get(f"https://{HOST}/jobs").text == PAGE
    assert cache.saves == [(HOST, 404, "")]
    assert sites.asked() == [(HOST, "/robots.txt"), (HOST, "/jobs")]


@pytest.mark.parametrize("status", [401, 403, 500, 503, 429, 418])
def test_robots_txt_other_statuses_refuse_the_page(status: int) -> None:
    sites = Sites({(HOST, "/robots.txt"): status_only(status), (HOST, "/jobs"): page()})
    cache = FakeRobotsCache()
    error = fetch_error(make_fetcher(sites, cache), f"https://{HOST}/jobs")
    assert error.reason == Reason.ROBOTS_DISALLOWED
    assert cache.saves == [(HOST, status, "")]
    assert sites.asked() == [(HOST, "/robots.txt")]


def test_robots_txt_403_refuses_the_page() -> None:
    sites = Sites({(HOST, "/robots.txt"): status_only(403), (HOST, "/jobs"): page()})
    error = fetch_error(make_fetcher(sites, FakeRobotsCache()), f"https://{HOST}/jobs")
    assert error.reason == Reason.ROBOTS_DISALLOWED
    assert (HOST, "/jobs") not in sites.asked()


def test_robots_txt_timing_out_refuses_the_page_for_this_run_only() -> None:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.raw_path.decode())
        if request.url.raw_path == b"/robots.txt":
            raise httpx.ReadTimeout("too slow", request=request)
        return page()()

    cache = FakeRobotsCache()
    fetcher = make_fetcher(handler, cache)
    error = fetch_error(fetcher, f"https://{HOST}/jobs")
    assert error.reason == Reason.ROBOTS_DISALLOWED
    assert asked == ["/robots.txt"]
    assert cache.saves == []  # SDD 6.5: nothing is allowed for this run, and nothing is saved

    # A second URL on the same fetcher is refused without asking for robots.txt again.
    assert fetch_error(fetcher, f"https://{HOST}/other").reason == Reason.ROBOTS_DISALLOWED
    assert asked == ["/robots.txt"]
    assert cache.loads == [HOST]

    # A new fetcher (the next run) asks for robots.txt again.
    assert (
        fetch_error(make_fetcher(handler, cache), f"https://{HOST}/jobs").reason == Reason.ROBOTS_DISALLOWED
    )
    assert asked == ["/robots.txt", "/robots.txt"]
    assert cache.saves == []


def test_robots_txt_too_large_refuses_the_page_and_is_not_saved() -> None:
    big = robots("User-agent: *\nAllow: /\n" + "#" * 20_000)
    sites = Sites({(HOST, "/robots.txt"): big, (HOST, "/jobs"): page()})
    cache = FakeRobotsCache()
    fetcher = make_fetcher(sites, cache)
    assert fetch_error(fetcher, f"https://{HOST}/jobs").reason == Reason.ROBOTS_DISALLOWED
    assert fetch_error(fetcher, f"https://{HOST}/other").reason == Reason.ROBOTS_DISALLOWED
    assert sites.asked() == [(HOST, "/robots.txt")]
    assert cache.saves == []


def test_a_robots_txt_time_out_is_not_saved_to_the_table(db: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("too slow", request=request)

    error = fetch_error(make_fetcher(handler, use_default_cache=True), f"https://{HOST}/jobs")
    assert error.reason == Reason.ROBOTS_DISALLOWED
    assert load_cached(HOST) is None


def test_a_redirect_of_robots_txt_is_not_followed() -> None:
    sites = Sites(
        {
            (HOST, "/robots.txt"): redirect(f"https://{HOST}/other-robots.txt"),
            (HOST, "/other-robots.txt"): robots("User-agent: *\nAllow: /\n"),
            (HOST, "/jobs"): page(),
        }
    )
    cache = FakeRobotsCache()
    error = fetch_error(make_fetcher(sites, cache), f"https://{HOST}/jobs")
    assert error.reason == Reason.ROBOTS_DISALLOWED
    assert sites.asked() == [(HOST, "/robots.txt")]
    assert cache.saves == [(HOST, 301, "")]


def test_robots_txt_on_a_private_address_is_refused_and_not_recorded() -> None:
    sites = Sites({(HOST, "/robots.txt"): robots(""), (HOST, "/jobs"): page()})
    cache = FakeRobotsCache()
    error = fetch_error(make_fetcher(sites, cache, addresses={HOST: "192.168.1.1"}), f"https://{HOST}/jobs")
    assert error.reason == Reason.VALIDATION_FAILED
    assert sites.requests == []
    assert cache.saves == []


def test_robots_txt_uses_the_scheme_of_the_page() -> None:
    sites = Sites({(HOST, "/robots.txt"): robots(""), (HOST, "/jobs"): page()})
    make_fetcher(sites, FakeRobotsCache()).get(f"http://{HOST}/jobs")
    assert [r.url.scheme for r in sites.requests] == ["http", "http"]


def test_two_gets_request_robots_txt_once() -> None:
    sites = Sites({(HOST, "/robots.txt"): robots(""), (HOST, "/a"): page(), (HOST, "/b"): page()})
    cache = FakeRobotsCache()
    fetcher = make_fetcher(sites, cache)
    fetcher.get(f"https://{HOST}/a")
    fetcher.get(f"https://{HOST}/b")
    assert sites.asked() == [(HOST, "/robots.txt"), (HOST, "/a"), (HOST, "/b")]
    assert cache.loads == [HOST]
    assert len(cache.saves) == 1


def test_a_cached_row_is_used_without_a_robots_request() -> None:
    sites = Sites({(HOST, "/robots.txt"): robots(""), (HOST, "/jobs"): page(), (HOST, "/private"): page()})
    cache = FakeRobotsCache({HOST: (200, "User-agent: JobScraper\nDisallow: /private\n")})
    fetcher = make_fetcher(sites, cache)
    assert fetcher.get(f"https://{HOST}/jobs").text == PAGE
    assert fetch_error(fetcher, f"https://{HOST}/private").reason == Reason.ROBOTS_DISALLOWED
    assert sites.asked() == [(HOST, "/jobs")]
    assert cache.saves == []


def test_a_redirect_to_a_disallowed_path_is_refused() -> None:
    sites = Sites(
        {
            (HOST, "/robots.txt"): robots("User-agent: *\nDisallow: /private\n"),
            (HOST, "/jobs"): redirect("/private/list"),
            (HOST, "/private/list"): page(),
        }
    )
    error = fetch_error(make_fetcher(sites, FakeRobotsCache()), f"https://{HOST}/jobs")
    assert error.reason == Reason.ROBOTS_DISALLOWED
    assert sites.asked() == [(HOST, "/robots.txt"), (HOST, "/jobs")]


def test_a_redirect_to_another_host_checks_that_hosts_robots_txt() -> None:
    sites = Sites(
        {
            (HOST, "/robots.txt"): robots(""),
            (HOST, "/jobs"): redirect(f"https://{OTHER_ALLOWED}/jobs"),
            (OTHER_ALLOWED, "/robots.txt"): robots("User-agent: *\nDisallow: /\n"),
            (OTHER_ALLOWED, "/jobs"): page(),
        }
    )
    cache = FakeRobotsCache()
    error = fetch_error(make_fetcher(sites, cache), f"https://{HOST}/jobs")
    assert error.reason == Reason.ROBOTS_DISALLOWED
    assert sites.asked() == [(HOST, "/robots.txt"), (HOST, "/jobs"), (OTHER_ALLOWED, "/robots.txt")]
    assert cache.loads == [HOST, OTHER_ALLOWED]


def test_a_host_that_is_not_allowed_is_refused_before_robots_txt() -> None:
    sites = Sites({})
    cache = FakeRobotsCache()
    error = fetch_error(make_fetcher(sites, cache), "https://elsewhere.example.com/jobs")
    assert error.reason == Reason.VALIDATION_FAILED
    assert cache.loads == []
    assert sites.requests == []


def test_the_default_cache_is_the_robots_cache_table(db: str) -> None:
    sites = Sites(
        {(HOST, "/robots.txt"): robots("User-agent: *\nDisallow: /private\n"), (HOST, "/jobs"): page()}
    )
    make_fetcher(sites, use_default_cache=True).get(f"https://{HOST}/jobs")
    row = load_cached(HOST)
    assert row is not None
    assert (row["status"], row["body"]) == (200, "User-agent: *\nDisallow: /private\n")

    # A second fetcher (a later run) reads the row and makes no robots.txt request.
    later = Sites({(HOST, "/jobs"): page(), (HOST, "/private"): page()})
    fetcher = make_fetcher(later, use_default_cache=True)
    fetcher.get(f"https://{HOST}/jobs")
    assert fetch_error(fetcher, f"https://{HOST}/private").reason == Reason.ROBOTS_DISALLOWED
    assert later.asked() == [(HOST, "/jobs")]
