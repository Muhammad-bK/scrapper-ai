"""LiveFetcher: retries after a passing problem (T-501, SDD 6.6). No network and no real waiting.

A MockTransport, a fake resolver, a fake clock whose ``sleep`` records every wait and moves the clock,
and an injected wall clock for Retry-After dates. The shared fakes come from test_fetch_pacing.py.
"""

import email.utils
import socket
from collections.abc import Callable

import httpx
import pytest

from src.budget_run import RunBudget
from src.config import Settings
from src.fetch import MAX_RETRY_AFTER_SECONDS, RETRY_WAITS, FetchError, FetchResult, LiveFetcher
from src.fetch_state import DatabaseFetchCounter
from src.models import Limits, Reason
from src.sites import create_site
from tests.test_fetch_pacing import FakeClock, FakeCounter, get_only_transport, never_stopped

HOST = "careers.example.org"
PUBLIC_IP = "93.184.216.34"
CONTACT = "https://scraper.example.net/contact"
PAGE = "<p>Invented job: Kite Inspector</p>"
URL = f"https://{HOST}/jobs"
WALL_NOW = 1_900_000_000.0  # a fixed wall-clock time, for Retry-After dates


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any attempt to resolve a name or open a socket fails the test."""

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a test tried to use the real network")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def fake_resolver(host: str, port: int, type: int = 0) -> list[tuple]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, port))]


class RobotsAllowAll:
    """A robots.txt cache that allows everything for every host, so robots.txt is never fetched."""

    def load(self, host: str) -> dict:
        return {"host": host, "status": 200, "body": "User-agent: *\nAllow: /\n"}

    def save(self, host: str, status: int, body: str) -> None:
        raise AssertionError("robots.txt should not be fetched here")


Answer = Callable[[httpx.Request], httpx.Response]


def page() -> Answer:
    return lambda request: httpx.Response(200, headers={"Content-Type": "text/html"}, content=PAGE.encode())


def status(code: int, **headers: str) -> Answer:
    names = {name.replace("_", "-"): value for name, value in headers.items()}
    return lambda request: httpx.Response(code, headers={"Content-Type": "text/plain", **names})


def timeout() -> Answer:
    def answer(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("too slow", request=request)

    return answer


class Script:
    """A MockTransport handler that gives each path its answers in order; the last one repeats.

    Every request is recorded with the clock's time when it arrived.
    """

    def __init__(self, clock: FakeClock, answers: dict[str, list[Answer]]):
        self.clock = clock
        self.answers = {path: list(items) for path, items in answers.items()}
        self.asked: list[tuple[str, float]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode()
        self.asked.append((path, self.clock()))
        items = self.answers.get(path)
        if not items:
            return httpx.Response(404, headers={"Content-Type": "text/plain"})
        answer = items.pop(0) if len(items) > 1 else items[0]
        return answer(request)

    def paths(self) -> list[str]:
        return [path for path, _ in self.asked]


def make_fetcher(
    script: Script,
    clock: FakeClock,
    *,
    site_id: int = 1,
    budget: RunBudget | None = None,
    counter: FakeCounter | DatabaseFetchCounter | None = None,
    stop_check: Callable[[], bool] = never_stopped,
    sleep: Callable[[float], None] | None = None,
    robots_cache: object | None = None,
    **settings: object,
) -> LiveFetcher:
    return LiveFetcher(
        site_id,
        [HOST],
        budget if budget is not None else RunBudget(Limits(), clock=lambda: 0.0),
        settings=Settings(scraper_contact=CONTACT, **settings),
        resolver=fake_resolver,
        transport=get_only_transport(script),
        sleep=sleep if sleep is not None else clock.sleep,
        clock=clock,
        wall_clock=lambda: WALL_NOW,
        robots_cache=robots_cache if robots_cache is not None else RobotsAllowAll(),
        stop_check=stop_check,
        counter=counter if counter is not None else FakeCounter(),
    )


def fetch_error(fetcher: LiveFetcher, url: str = URL) -> FetchError:
    with pytest.raises(FetchError) as caught:
        fetcher.get(url)
    return caught.value


def run(answers: list[Answer], **kwargs: object) -> tuple[Script, FakeClock, LiveFetcher]:
    clock = FakeClock()
    script = Script(clock, {"/jobs": answers})
    return script, clock, make_fetcher(script, clock, **kwargs)


# --- retried reasons ----------------------------------------------------------------------------


def test_two_site_errors_then_success_waits_two_then_eight_seconds() -> None:
    script, clock, fetcher = run([status(500), status(500), page()])
    result = fetcher.get(URL)
    assert isinstance(result, FetchResult)
    assert result.text == PAGE
    assert clock.sleeps == [2.0, 8.0]
    assert script.asked == [("/jobs", 0.0), ("/jobs", 2.0), ("/jobs", 10.0)]


def test_four_site_errors_raise_site_error_after_exactly_four_requests() -> None:
    script, clock, fetcher = run([status(500)])
    error = fetch_error(fetcher)
    assert (error.reason, error.status) == (Reason.SITE_ERROR, 500)
    assert len(script.asked) == 4 == 1 + len(RETRY_WAITS)
    assert clock.sleeps == [2.0, 8.0, 30.0]


def test_a_time_out_then_success() -> None:
    script, clock, fetcher = run([timeout(), page()])
    assert fetcher.get(URL).text == PAGE
    assert len(script.asked) == 2
    assert clock.sleeps == [2.0]


def test_four_time_outs_raise_timed_out() -> None:
    script, _clock, fetcher = run([timeout()])
    assert fetch_error(fetcher).reason == Reason.TIMED_OUT
    assert len(script.asked) == 4


def test_a_429_without_retry_after_uses_the_normal_wait() -> None:
    script, clock, fetcher = run([status(429), page()])
    assert fetcher.get(URL).text == PAGE
    assert clock.sleeps == [2.0]
    assert len(script.asked) == 2


def test_a_retry_on_a_redirect_hop_retries_that_hop_only() -> None:
    clock = FakeClock()
    script = Script(
        clock,
        {
            "/old": [lambda request: httpx.Response(301, headers={"Location": "/new"})],
            "/new": [status(503), page()],
        },
    )
    result = make_fetcher(script, clock).get(f"https://{HOST}/old")
    assert result.url == f"https://{HOST}/new"
    assert script.paths() == ["/old", "/new", "/new"]


# --- Retry-After --------------------------------------------------------------------------------


def test_429_with_retry_after_five_waits_five_seconds() -> None:
    script, clock, fetcher = run([status(429, Retry_After="5"), page()])
    assert fetcher.get(URL).text == PAGE
    assert clock.sleeps == [5.0]
    assert script.asked == [("/jobs", 0.0), ("/jobs", 5.0)]


def test_429_with_retry_after_three_hundred_is_rate_limited_at_once() -> None:
    script, clock, fetcher = run([status(429, Retry_After="300"), page()])
    error = fetch_error(fetcher)
    assert error.reason == Reason.RATE_LIMITED
    assert error.detail == "the site asked for a long wait"
    assert len(script.asked) == 1
    assert clock.sleeps == []


def test_retry_after_of_exactly_the_limit_is_obeyed() -> None:
    limit = int(MAX_RETRY_AFTER_SECONDS)
    _script, clock, fetcher = run([status(429, Retry_After=str(limit)), page()])
    assert fetcher.get(URL).text == PAGE
    assert clock.sleeps == [float(limit)]


def test_retry_after_one_second_past_the_limit_is_refused() -> None:
    script, _clock, fetcher = run([status(503, Retry_After=str(int(MAX_RETRY_AFTER_SECONDS) + 1)), page()])
    assert fetch_error(fetcher).reason == Reason.RATE_LIMITED
    assert len(script.asked) == 1


def test_503_with_an_http_date_ten_seconds_ahead_waits_about_ten_seconds() -> None:
    date = email.utils.formatdate(WALL_NOW + 10, usegmt=True)
    _script, clock, fetcher = run([status(503, Retry_After=date), page()])
    assert fetcher.get(URL).text == PAGE
    assert len(clock.sleeps) == 1
    assert clock.sleeps[0] == pytest.approx(10.0, abs=1.0)


def test_an_http_date_far_ahead_is_refused() -> None:
    date = email.utils.formatdate(WALL_NOW + 3600, usegmt=True)
    script, clock, fetcher = run([status(503, Retry_After=date), page()])
    assert fetch_error(fetcher).detail == "the site asked for a long wait"
    assert len(script.asked) == 1
    assert clock.sleeps == []


def test_an_http_date_in_the_past_still_keeps_the_spacing() -> None:
    date = email.utils.formatdate(WALL_NOW - 60, usegmt=True)
    script, clock, fetcher = run([status(429, Retry_After=date), page()])
    assert fetcher.get(URL).text == PAGE
    assert script.asked == [("/jobs", 0.0), ("/jobs", 2.0)]
    assert sum(clock.sleeps) == 2.0


@pytest.mark.parametrize("value", ["soon", "", "-5", "1.5", "1e3", "Someday, 99 Never 2027"])
def test_a_retry_after_that_cannot_be_read_is_rate_limited_at_once(value: str) -> None:
    script, clock, fetcher = run([status(429, Retry_After=value), page()])
    error = fetch_error(fetcher)
    assert error.reason == Reason.RATE_LIMITED
    assert error.detail == "the site asked for a long wait"
    assert len(script.asked) == 1
    assert clock.sleeps == []


def test_a_short_retry_after_never_breaks_the_two_second_spacing() -> None:
    script, clock, fetcher = run([status(429, Retry_After="1"), page()])
    assert fetcher.get(URL).text == PAGE
    assert script.asked == [("/jobs", 0.0), ("/jobs", 2.0)]
    assert clock.sleeps == [1.0, 1.0]  # the Retry-After, then the rest of the spacing


def test_retry_after_on_a_500_is_ignored() -> None:
    _script, clock, fetcher = run([status(500, Retry_After="300"), page()])
    assert fetcher.get(URL).text == PAGE
    assert clock.sleeps == [2.0]


def test_the_error_carries_the_retry_after() -> None:
    _script, _clock, fetcher = run([status(429, Retry_After="7")])
    error = fetch_error(fetcher)
    assert (error.reason, error.status, error.retry_after) == (Reason.RATE_LIMITED, 429, 7.0)


# --- never retried ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        (404, Reason.STRUCTURE_CHANGED),
        (410, Reason.STRUCTURE_CHANGED),
        (401, Reason.BLOCKED),
        (403, Reason.BLOCKED),
        (451, Reason.BLOCKED),
        (418, Reason.UNSUPPORTED),
    ],
)
def test_final_statuses_are_not_retried(code: int, reason: Reason) -> None:
    script, clock, fetcher = run([status(code), page()])
    assert fetch_error(fetcher).reason == reason
    assert len(script.asked) == 1
    assert clock.sleeps == []


def test_a_redirect_to_a_host_that_is_not_allowed_is_not_retried() -> None:
    redirect = [lambda request: httpx.Response(302, headers={"Location": "https://inside.example/"})]
    script, clock, fetcher = run(redirect)
    error = fetch_error(fetcher)
    assert error.reason == Reason.VALIDATION_FAILED
    assert len(script.asked) == 1
    assert clock.sleeps == []


def test_a_wrong_content_type_is_not_retried() -> None:
    wrong = lambda request: httpx.Response(200, headers={"Content-Type": "application/octet-stream"})  # noqa: E731
    script, _clock, fetcher = run([wrong, page()])
    assert fetch_error(fetcher).reason == Reason.UNSUPPORTED
    assert len(script.asked) == 1


def test_a_compressed_answer_is_not_retried() -> None:
    packed = status(200, Content_Encoding="gzip")
    script, _clock, fetcher = run([packed, page()])
    assert fetch_error(fetcher).reason == Reason.UNSUPPORTED
    assert len(script.asked) == 1


def test_robots_txt_is_not_retried() -> None:
    class FreshRobots:
        def load(self, host: str) -> None:
            return None

        def save(self, host: str, status: int, body: str) -> None:
            pass

    clock = FakeClock()
    script = Script(clock, {"/robots.txt": [status(503)], "/jobs": [page()]})
    fetcher = make_fetcher(script, clock, robots_cache=FreshRobots())
    assert fetch_error(fetcher).reason == Reason.ROBOTS_DISALLOWED
    assert script.paths() == ["/robots.txt"]
    assert clock.sleeps == []


# --- every try is a request ---------------------------------------------------------------------


def test_each_try_adds_one_to_the_daily_counter_and_the_run_budget(db: str) -> None:
    site_id = create_site(URL, "Invented careers", [HOST])
    budget = RunBudget(Limits(), clock=lambda: 0.0)
    counter = DatabaseFetchCounter(site_id)
    answers = [status(500), status(503), page()]
    script, _clock, fetcher = run(answers, site_id=site_id, budget=budget, counter=counter)
    assert fetcher.get(URL).text == PAGE
    assert len(script.asked) == 3
    assert counter.count_today() == 3
    assert budget.requests == 3


def test_the_daily_cap_stops_a_retry_and_is_not_itself_retried() -> None:
    counter = FakeCounter(start=1998)
    script, clock, fetcher = run([status(500)], counter=counter, scraper_daily_request_cap=2000)
    error = fetch_error(fetcher)
    assert (error.reason, error.detail) == (Reason.RATE_LIMITED, "daily request cap reached")
    assert len(script.asked) == 2
    assert counter.added == 2
    assert clock.sleeps == [2.0, 8.0]  # the wait before the refused third try, and no more


def test_a_budget_exhausted_after_the_first_try_raises_limit_reached() -> None:
    budget = RunBudget(Limits(max_requests=1), clock=lambda: 0.0)
    script, _clock, fetcher = run([status(500), page()], budget=budget)
    error = fetch_error(fetcher)
    assert (error.reason, error.detail) == (Reason.LIMIT_REACHED, "max_requests")
    assert len(script.asked) == 1


def test_a_budget_whose_time_runs_out_during_the_wait_raises_limit_reached() -> None:
    clock = FakeClock()
    budget = RunBudget(Limits(max_seconds=20), clock=clock)
    script = Script(clock, {"/jobs": [status(500)]})
    error = fetch_error(make_fetcher(script, clock, budget=budget))
    assert (error.reason, error.detail) == (Reason.LIMIT_REACHED, "max_seconds")
    assert len(script.asked) == 3  # tries at 0, 2 and 10 seconds; the 30-second wait passes 20
    assert clock.sleeps == [2.0, 8.0, 30.0]


def test_a_site_stopped_during_the_wait_raises_kill_switch() -> None:
    clock = FakeClock()
    stopped = [False]

    def sleep(seconds: float) -> None:
        clock.sleep(seconds)
        stopped[0] = True

    script = Script(clock, {"/jobs": [status(500), page()]})
    fetcher = make_fetcher(script, clock, stop_check=lambda: stopped[0], sleep=sleep)
    assert fetch_error(fetcher).reason == Reason.KILL_SWITCH
    assert len(script.asked) == 1
    assert clock.sleeps == [2.0]
