"""LiveFetcher: spacing, the daily cap and the stop switches (T-108). No network, no real waiting.

A MockTransport, a fake resolver, a fake clock and a fake sleep only. The helpers at the top are shared
with test_fetch_one.py and test_fetch_redirects_robots.py: every fake transport in the three files goes
through ``only_get``, so any request that is not ``GET`` fails the test (SEC-9).
"""

import socket
import threading
from collections.abc import Callable

import httpx
import pytest

from src.budget_run import RunBudget
from src.config import Settings
from src.db import connection
from src.fetch import RETRY_WAITS, FetchError, LiveFetcher
from src.fetch_state import DatabaseFetchCounter, database_stop_check
from src.models import Limits, Reason
from src.sites import create_site

# --- shared helpers -----------------------------------------------------------------------------

Handler = Callable[[httpx.Request], httpx.Response]


def only_get(handler: Handler) -> Handler:
    """Wrap a MockTransport handler: the fetcher may send ``GET`` and nothing else."""

    def checked(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET", f"the fetcher sent {request.method}"
        return handler(request)

    return checked


def get_only_transport(handler: Handler) -> httpx.MockTransport:
    return httpx.MockTransport(only_get(handler))


def never_stopped() -> bool:
    return False


def no_sleep(seconds: float) -> None:
    """For tests about something else: spacing is tested in this file, with ``FakeClock``."""


class FakeCounter:
    """An in-memory daily counter that starts at ``start``."""

    def __init__(self, start: int = 0):
        self.start = start
        self.added = 0

    def count_today(self) -> int:
        return self.start + self.added

    def add_one(self) -> None:
        self.added += 1


class FakeClock:
    """A clock that only moves when told to, or when something sleeps on it."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


# --- this file's fixtures -----------------------------------------------------------------------

HOST = "careers.example.org"
PUBLIC_IP = "93.184.216.34"
CONTACT = "https://scraper.example.net/contact"
PAGE = "<p>Invented job: Lighthouse Keeper</p>"
ROBOTS = "User-agent: *\nAllow: /\n"


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any attempt to resolve a name or open a socket fails the test."""

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a test tried to use the real network")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def fake_resolver(host: str, port: int, type: int = 0) -> list[tuple]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, port))]


class Site:
    """A MockTransport handler that answers by path, and records each path with the clock's time."""

    def __init__(self, clock: Callable[[], float], answers: dict[str, Callable[[], httpx.Response]]):
        self.clock = clock
        self.answers = answers
        self.asked: list[tuple[str, float]] = []
        self._lock = threading.Lock()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode()
        with self._lock:
            self.asked.append((path, self.clock()))
        if path not in self.answers:
            return httpx.Response(404, headers={"Content-Type": "text/plain"})
        return self.answers[path]()

    def paths(self) -> list[str]:
        return [path for path, _ in self.asked]


def html(body: str = PAGE) -> Callable[[], httpx.Response]:
    return lambda: httpx.Response(200, headers={"Content-Type": "text/html"}, content=body.encode())


def text(body: str) -> Callable[[], httpx.Response]:
    return lambda: httpx.Response(200, headers={"Content-Type": "text/plain"}, content=body.encode())


class RobotsRows:
    """In-memory robots.txt cache. ``known`` hosts allow everything; any other host is fetched fresh."""

    def __init__(self, known: bool = True):
        self.rows: dict[str, dict] = {HOST: {"host": HOST, "status": 200, "body": ROBOTS}} if known else {}

    def load(self, host: str) -> dict | None:
        return self.rows.get(host)

    def save(self, host: str, status: int, body: str) -> None:
        self.rows[host] = {"host": host, "status": status, "body": body}


def make_fetcher(
    handler: Handler,
    clock: FakeClock,
    *,
    site_id: int = 1,
    counter: FakeCounter | None = None,
    stop_check: Callable[[], bool] = never_stopped,
    robots_known: bool = True,
    use_database: bool = False,
    **settings: object,
) -> LiveFetcher:
    extra: dict[str, object] = {}
    if not use_database:
        extra = {"stop_check": stop_check, "counter": counter if counter is not None else FakeCounter()}
    return LiveFetcher(
        site_id,
        [HOST],
        RunBudget(Limits(), clock=lambda: 0.0),
        settings=Settings(scraper_contact=CONTACT, **settings),
        resolver=fake_resolver,
        transport=get_only_transport(handler),
        sleep=clock.sleep,
        clock=clock,
        robots_cache=RobotsRows(robots_known),
        **extra,
    )


def fetch_error(fetcher: LiveFetcher, url: str = f"https://{HOST}/jobs") -> FetchError:
    with pytest.raises(FetchError) as caught:
        fetcher.get(url)
    return caught.value


# --- GET only -----------------------------------------------------------------------------------


def test_the_shared_helper_refuses_any_other_method() -> None:
    handler = only_get(lambda request: httpx.Response(200))
    assert handler(httpx.Request("GET", f"https://{HOST}/")).status_code == 200
    for method in ("POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
        with pytest.raises(AssertionError):
            handler(httpx.Request(method, f"https://{HOST}/"))


# --- stop switches ------------------------------------------------------------------------------


def test_a_stop_raises_kill_switch_and_nothing_is_sent() -> None:
    clock = FakeClock()
    site = Site(clock, {"/jobs": html()})
    counter = FakeCounter()
    error = fetch_error(make_fetcher(site, clock, counter=counter, stop_check=lambda: True))
    assert error.reason == Reason.KILL_SWITCH
    assert site.asked == []
    assert counter.added == 0


def test_a_stop_also_holds_back_the_robots_txt_request() -> None:
    clock = FakeClock()
    site = Site(clock, {"/robots.txt": text(ROBOTS), "/jobs": html()})
    error = fetch_error(make_fetcher(site, clock, stop_check=lambda: True, robots_known=False))
    assert error.reason == Reason.KILL_SWITCH
    assert site.asked == []


def test_a_stop_turned_on_during_a_redirect_chain_stops_the_next_hop() -> None:
    clock = FakeClock()
    site = Site(
        clock,
        {"/old": lambda: httpx.Response(301, headers={"Location": "/new"}), "/new": html()},
    )
    fetcher = make_fetcher(site, clock, stop_check=lambda: len(site.asked) > 0)
    assert fetch_error(fetcher, f"https://{HOST}/old").reason == Reason.KILL_SWITCH
    assert site.paths() == ["/old"]


# --- daily cap ----------------------------------------------------------------------------------


def test_at_the_daily_cap_get_raises_rate_limited_and_nothing_is_sent() -> None:
    clock = FakeClock()
    site = Site(clock, {"/jobs": html()})
    counter = FakeCounter(start=2000)  # the default SCRAPER_DAILY_REQUEST_CAP
    error = fetch_error(make_fetcher(site, clock, counter=counter))
    assert error.reason == Reason.RATE_LIMITED
    assert error.detail == "daily request cap reached"
    assert site.asked == []
    assert counter.added == 0


def test_the_cap_counts_robots_txt_requests_too() -> None:
    clock = FakeClock()
    site = Site(clock, {"/robots.txt": text(ROBOTS), "/jobs": html(), "/more": html()})
    counter = FakeCounter()
    fetcher = make_fetcher(site, clock, counter=counter, robots_known=False, scraper_daily_request_cap=2)
    assert fetcher.get(f"https://{HOST}/jobs").text == PAGE
    assert fetch_error(fetcher, f"https://{HOST}/more").reason == Reason.RATE_LIMITED
    assert site.paths() == ["/robots.txt", "/jobs"]
    assert counter.added == 2


# --- spacing ------------------------------------------------------------------------------------


def test_two_gets_half_a_second_apart_sleep_one_and_a_half_seconds() -> None:
    clock = FakeClock()
    site = Site(clock, {"/jobs": html()})
    fetcher = make_fetcher(site, clock)
    fetcher.get(f"https://{HOST}/jobs")
    clock.now += 0.5
    fetcher.get(f"https://{HOST}/jobs")
    assert clock.sleeps == [1.5]
    assert site.asked == [("/jobs", 0.0), ("/jobs", 2.0)]


def test_two_gets_three_seconds_apart_do_not_sleep() -> None:
    clock = FakeClock()
    site = Site(clock, {"/jobs": html()})
    fetcher = make_fetcher(site, clock)
    fetcher.get(f"https://{HOST}/jobs")
    clock.now += 3.0
    fetcher.get(f"https://{HOST}/jobs")
    assert clock.sleeps == []


def test_the_first_request_does_not_sleep() -> None:
    clock = FakeClock()
    make_fetcher(Site(clock, {"/jobs": html()}), clock).get(f"https://{HOST}/jobs")
    assert clock.sleeps == []


def test_the_page_waits_after_a_fresh_robots_txt_request() -> None:
    clock = FakeClock()
    site = Site(clock, {"/robots.txt": text(ROBOTS), "/jobs": html()})
    make_fetcher(site, clock, robots_known=False).get(f"https://{HOST}/jobs")
    assert clock.sleeps == [2.0]
    assert site.asked == [("/robots.txt", 0.0), ("/jobs", 2.0)]


def test_the_wait_is_measured_from_when_the_last_request_started() -> None:
    clock = FakeClock()

    def slow_page() -> httpx.Response:
        clock.now += 1.5  # the answer takes 1.5 seconds to arrive
        return html()()

    site = Site(clock, {"/jobs": slow_page})
    fetcher = make_fetcher(site, clock)
    fetcher.get(f"https://{HOST}/jobs")
    fetcher.get(f"https://{HOST}/jobs")
    assert clock.sleeps == [0.5]


def test_the_interval_setting_is_used() -> None:
    clock = FakeClock()
    fetcher = make_fetcher(Site(clock, {"/jobs": html()}), clock, scraper_min_interval_seconds=5.0)
    fetcher.get(f"https://{HOST}/jobs")
    fetcher.get(f"https://{HOST}/jobs")
    assert clock.sleeps == [5.0]


def test_a_second_fetcher_for_the_same_site_waits_too() -> None:
    clock = FakeClock()
    site = Site(clock, {"/jobs": html()})
    make_fetcher(site, clock, site_id=7).get(f"https://{HOST}/jobs")
    clock.now += 0.5
    make_fetcher(site, clock, site_id=7).get(f"https://{HOST}/jobs")
    assert clock.sleeps == [1.5]


def test_another_site_does_not_wait() -> None:
    clock = FakeClock()
    site = Site(clock, {"/jobs": html()})
    make_fetcher(site, clock, site_id=8).get(f"https://{HOST}/jobs")
    make_fetcher(site, clock, site_id=9).get(f"https://{HOST}/jobs")
    assert clock.sleeps == []


def test_threads_on_one_site_are_spaced_two_seconds_apart() -> None:
    clock = FakeClock()
    site = Site(clock, {"/jobs": html()})
    fetchers = [make_fetcher(site, clock, site_id=11) for _ in range(4)]
    threads = [threading.Thread(target=fetcher.get, args=(f"https://{HOST}/jobs",)) for fetcher in fetchers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    # The wait and the start are taken under one lock per site: each thread after the first waits the
    # full two seconds after the one before it, so the four requests start at 0, 2, 4 and 6.
    assert len(site.asked) == 4
    assert clock.sleeps == [2.0, 2.0, 2.0]
    assert clock.now == 6.0


def test_a_refused_request_does_not_count_or_move_the_spacing() -> None:
    clock = FakeClock()
    counter = FakeCounter()
    site = Site(clock, {"/jobs": html()})
    stopped = [True]
    fetcher = make_fetcher(site, clock, counter=counter, stop_check=lambda: stopped[0])
    assert fetch_error(fetcher).reason == Reason.KILL_SWITCH
    stopped[0] = False
    fetcher.get(f"https://{HOST}/jobs")
    assert clock.sleeps == []
    assert counter.added == 1


# --- counting -----------------------------------------------------------------------------------


def test_a_redirect_with_a_fresh_robots_txt_counts_three_requests() -> None:
    clock = FakeClock()
    site = Site(
        clock,
        {
            "/robots.txt": text(ROBOTS),
            "/old": lambda: httpx.Response(301, headers={"Location": "/new"}),
            "/new": html(),
        },
    )
    counter = FakeCounter()
    result = make_fetcher(site, clock, counter=counter, robots_known=False).get(f"https://{HOST}/old")
    assert result.url == f"https://{HOST}/new"
    assert site.paths() == ["/robots.txt", "/old", "/new"]
    assert counter.added == 3
    assert clock.sleeps == [2.0, 2.0]


def test_a_request_that_times_out_still_counts() -> None:
    clock = FakeClock()

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("too slow", request=request)

    counter = FakeCounter()
    assert fetch_error(make_fetcher(handler, clock, counter=counter)).reason == Reason.TIMED_OUT
    assert counter.added == 1 + len(RETRY_WAITS)  # every try counts; a time-out is tried again (T-501)


def test_an_error_status_still_counts() -> None:
    clock = FakeClock()
    counter = FakeCounter()
    site = Site(clock, {})  # every path is a 404
    assert fetch_error(make_fetcher(site, clock, counter=counter)).reason == Reason.STRUCTURE_CHANGED
    assert counter.added == 1


# --- database-backed defaults -------------------------------------------------------------------


def test_the_default_counter_counts_today_for_the_site(db: str) -> None:
    site_id = create_site(f"https://{HOST}/jobs", "Invented careers", [HOST])
    other_id = create_site("https://jobs.example.net/", "Other invented careers", [])
    counter = DatabaseFetchCounter(site_id)
    assert counter.count_today() == 0
    counter.add_one()
    assert counter.count_today() == 1
    counter.add_one()
    assert counter.count_today() == 2
    assert DatabaseFetchCounter(other_id).count_today() == 0
    with connection() as conn:
        query = "SELECT site_id, day = current_date AS today, requests FROM fetch_counters"
        rows = conn.execute(query).fetchall()
    assert rows == [{"site_id": site_id, "today": True, "requests": 2}]


def test_the_default_stop_check_follows_both_switches(db: str) -> None:
    site_id = create_site(f"https://{HOST}/jobs", "Invented careers", [HOST])
    stop_check = database_stop_check(site_id)
    assert stop_check() is False
    with connection() as conn:
        conn.execute("UPDATE sites SET stopped = true WHERE id = %s", (site_id,))
    assert stop_check() is True
    with connection() as conn:
        conn.execute("UPDATE sites SET stopped = false WHERE id = %s", (site_id,))
    assert stop_check() is False
    with connection() as conn:
        conn.execute("UPDATE service_state SET value = 'true'::jsonb WHERE key = 'stop_all'")
    assert stop_check() is True


def test_a_fetcher_with_the_defaults_counts_and_stops_in_the_database(db: str) -> None:
    site_id = create_site(f"https://{HOST}/jobs", "Invented careers", [HOST])
    clock = FakeClock()
    site = Site(clock, {"/jobs": html()})
    fetcher = make_fetcher(site, clock, site_id=site_id, use_database=True)
    assert fetcher.get(f"https://{HOST}/jobs").text == PAGE
    assert DatabaseFetchCounter(site_id).count_today() == 1

    with connection() as conn:
        conn.execute("UPDATE service_state SET value = 'true'::jsonb WHERE key = 'stop_all'")
    assert fetch_error(fetcher).reason == Reason.KILL_SWITCH
    assert site.paths() == ["/jobs"]
    assert DatabaseFetchCounter(site_id).count_today() == 1


def test_a_fetcher_with_the_defaults_obeys_the_daily_cap(db: str) -> None:
    site_id = create_site(f"https://{HOST}/jobs", "Invented careers", [HOST])
    with connection() as conn:
        conn.execute(
            "INSERT INTO fetch_counters (site_id, day, requests) VALUES (%s, current_date, 2000)", (site_id,)
        )
    clock = FakeClock()
    site = Site(clock, {"/jobs": html()})
    fetcher = make_fetcher(site, clock, site_id=site_id, use_database=True)
    assert fetch_error(fetcher).reason == Reason.RATE_LIMITED
    assert site.asked == []
