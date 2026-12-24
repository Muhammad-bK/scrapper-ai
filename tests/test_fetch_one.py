"""LiveFetcher, one request (T-106). No network: an httpx MockTransport and a fake resolver only."""

import gzip
import itertools
import socket
from collections.abc import Callable, Iterator

import httpx
import pytest

from src.budget_run import RunBudget
from src.config import Settings
from src.fetch import RETRY_WAITS, FetchError, FetchResult, LiveFetcher
from src.models import Limits, Reason
from tests.test_fetch_pacing import FakeCounter, get_only_transport, never_stopped, no_sleep

HOST = "careers.example.org"
PUBLIC_IP = "93.184.216.34"
CONTACT = "https://scraper.example.net/contact"
SMALL_CAP = 1000


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any attempt to resolve a name or open a socket fails the test."""

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a test tried to use the real network")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def fake_resolver(ip: str = PUBLIC_IP) -> Callable[..., list[tuple]]:
    def resolve(host: str, port: int, type: int = 0) -> list[tuple]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    return resolve


class Recorder:
    """A MockTransport handler that records every request and answers with a fixed response."""

    def __init__(self, make_response: Callable[[], httpx.Response]):
        self.make_response = make_response
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.make_response()


def respond(
    status: int = 200, content_type: str | None = "text/html; charset=utf-8", body: bytes = b"<p>Hi</p>"
) -> Recorder:
    headers = {"Content-Type": content_type} if content_type is not None else {}
    return Recorder(lambda: httpx.Response(status, headers=headers, content=body))


class NoRobotsRules:
    """A robots.txt cache whose every host has no robots.txt (404): everything is allowed, nothing is fetched.

    robots.txt itself is tested in test_fetch_redirects_robots.py (T-107).
    """

    def load(self, host: str) -> dict:
        return {"host": host, "status": 404, "body": ""}

    def save(self, host: str, status: int, body: str) -> None:
        raise AssertionError("robots.txt should not be fetched here")


def settings(**changes: object) -> Settings:
    values: dict[str, object] = {"scraper_contact": CONTACT, "scraper_max_response_bytes": SMALL_CAP}
    values.update(changes)
    return Settings(**values)


def make_fetcher(
    handler: Recorder,
    *,
    resolver: Callable[..., list[tuple]] | None = None,
    allowed_hosts: list[str] | None = None,
    config: Settings | None = None,
    budget: RunBudget | None = None,
    clock: Callable[[], float] | None = None,
) -> LiveFetcher:
    return LiveFetcher(
        site_id=1,
        allowed_hosts=allowed_hosts if allowed_hosts is not None else [HOST],
        budget=budget if budget is not None else RunBudget(Limits()),
        settings=config if config is not None else settings(),
        resolver=resolver if resolver is not None else fake_resolver(),
        transport=get_only_transport(handler),
        sleep=no_sleep,
        clock=clock if clock is not None else (lambda: 0.0),
        robots_cache=NoRobotsRules(),
        stop_check=never_stopped,
        counter=FakeCounter(),
    )


URL = f"https://{HOST}/jobs?page=1"


def fetch_error(fetcher: LiveFetcher, url: str = URL, **kwargs: object) -> FetchError:
    with pytest.raises(FetchError) as caught:
        fetcher.get(url, **kwargs)
    return caught.value


# --- success ------------------------------------------------------------------------------------


def test_success_connects_to_the_checked_address_with_the_real_host() -> None:
    handler = respond(body="<p>Jobs – café</p>".encode())
    result = make_fetcher(handler).get(f"https://{HOST}/jobs?page=1")

    assert isinstance(result, FetchResult)
    assert result.text == "<p>Jobs – café</p>"
    assert result.status == 200
    assert result.content_type == "text/html"
    assert result.url == f"https://{HOST}/jobs?page=1"
    assert result.bytes_read == len("<p>Jobs – café</p>".encode())

    [request] = handler.requests
    assert request.method == "GET"
    assert request.url.host == PUBLIC_IP
    assert request.url.scheme == "https"
    assert request.url.raw_path == b"/jobs?page=1"
    assert request.headers["Host"] == HOST
    assert CONTACT in request.headers["User-Agent"]
    assert request.headers["User-Agent"] == f"JobScraper/0.1 (+{CONTACT})"
    assert request.extensions["sni_hostname"] == HOST


def test_only_the_three_headers_are_sent_and_no_cookies() -> None:
    handler = respond()
    make_fetcher(handler).get(f"https://{HOST}/")
    [request] = handler.requests
    assert sorted(name.lower() for name in request.headers.keys()) == ["accept", "host", "user-agent"]
    assert request.headers["Accept"] == "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1"
    assert "cookie" not in request.headers


def test_json_accept_header() -> None:
    handler = respond(content_type="application/json", body=b'{"jobs": []}')
    result = make_fetcher(handler).get(f"https://{HOST}/api", accept="json")
    assert handler.requests[0].headers["Accept"] == "application/json"
    assert result.text == '{"jobs": []}'


def test_http_sends_no_sni_extension() -> None:
    handler = respond()
    make_fetcher(handler).get(f"http://{HOST}/")
    [request] = handler.requests
    assert request.url.scheme == "http"
    assert request.url.host == PUBLIC_IP
    assert "sni_hostname" not in request.extensions


def test_a_cookie_from_one_response_is_not_sent_again() -> None:
    handler = Recorder(
        lambda: httpx.Response(200, headers={"Content-Type": "text/html", "Set-Cookie": "s=1"}, content=b"x")
    )
    fetcher = make_fetcher(handler)
    fetcher.get(f"https://{HOST}/")
    fetcher.get(f"https://{HOST}/")
    assert "cookie" not in handler.requests[1].headers


def test_proxy_settings_from_the_environment_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:3128")
    handler = respond()
    make_fetcher(handler).get(f"https://{HOST}/")
    assert handler.requests[0].url.host == PUBLIC_IP


def test_ipv6_address_is_written_in_brackets() -> None:
    def resolve(host: str, port: int, type: int = 0) -> list[tuple]:
        return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:2800:220:1::1", port, 0, 0))]

    handler = respond()
    make_fetcher(handler, resolver=resolve).get(f"https://{HOST}/")
    [request] = handler.requests
    assert request.url.host == "2606:2800:220:1::1"
    assert request.headers["Host"] == HOST


def test_charset_from_the_response_is_used() -> None:
    handler = respond(content_type="text/html; charset=ISO-8859-1", body="café".encode("latin-1"))
    assert make_fetcher(handler).get(f"https://{HOST}/").text == "café"


def test_bad_bytes_are_replaced_not_fatal() -> None:
    handler = respond(content_type="text/html", body=b"ok \xff\xfe")
    assert make_fetcher(handler).get(f"https://{HOST}/").text.startswith("ok ")


def test_unknown_charset_falls_back_to_utf8() -> None:
    handler = respond(content_type="text/html; charset=no-such-thing", body="é".encode())
    assert make_fetcher(handler).get(f"https://{HOST}/").text == "é"


# --- refused before any request -----------------------------------------------------------------


def test_host_not_allowed_is_refused_without_a_request() -> None:
    handler = respond()
    error = fetch_error(make_fetcher(handler), "https://other.example.org/")
    assert error.reason == Reason.VALIDATION_FAILED
    assert error.detail == "host not allowed"
    assert handler.requests == []


def test_private_address_from_the_resolver_is_refused_without_a_request() -> None:
    handler = respond()
    error = fetch_error(make_fetcher(handler, resolver=fake_resolver("10.0.0.5")))
    assert error.reason == Reason.VALIDATION_FAILED
    assert handler.requests == []


def test_resolver_failure_is_validation_failed() -> None:
    def broken(host: str, port: int, type: int = 0) -> list[tuple]:
        raise socket.gaierror("no such host")

    handler = respond()
    assert fetch_error(make_fetcher(handler, resolver=broken)).reason == Reason.VALIDATION_FAILED
    assert handler.requests == []


def test_ip_literal_url_is_refused() -> None:
    handler = respond()
    error = fetch_error(make_fetcher(handler, allowed_hosts=["127.0.0.1"]), "http://127.0.0.1/")
    assert error.reason == Reason.VALIDATION_FAILED
    assert handler.requests == []


@pytest.mark.parametrize(
    "url", ["ftp://careers.example.org/", f"https://user:pw@{HOST}/", f"https://{HOST}:8443/"]
)
def test_bad_urls_are_refused(url: str) -> None:
    handler = respond()
    assert fetch_error(make_fetcher(handler), url).reason == Reason.VALIDATION_FAILED
    assert handler.requests == []


@pytest.mark.parametrize("contact", [None, "", "   "])
def test_missing_contact_is_refused(contact: str | None) -> None:
    handler = respond()
    error = fetch_error(make_fetcher(handler, config=settings(scraper_contact=contact)))
    assert error.reason == Reason.VALIDATION_FAILED
    assert error.detail == "SCRAPER_CONTACT is not set"
    assert handler.requests == []


def test_contact_that_would_break_the_header_is_refused() -> None:
    handler = respond()
    error = fetch_error(make_fetcher(handler, config=settings(scraper_contact="a\r\nX-Evil: 1")))
    assert error.reason == Reason.VALIDATION_FAILED
    assert handler.requests == []


def test_exhausted_budget_is_refused_without_a_request() -> None:
    budget = RunBudget(Limits(max_requests=1), clock=lambda: 0.0)
    budget.charge(0)
    handler = respond()
    error = fetch_error(make_fetcher(handler, budget=budget))
    assert error.reason == Reason.LIMIT_REACHED
    assert error.detail == "max_requests"
    assert handler.requests == []


# --- size and time limits -----------------------------------------------------------------------


def test_body_larger_than_the_cap_is_unsupported() -> None:
    handler = respond(body=b"x" * (SMALL_CAP + 1))
    budget = RunBudget(Limits(), clock=lambda: 0.0)
    error = fetch_error(make_fetcher(handler, budget=budget))
    assert error.reason == Reason.UNSUPPORTED
    assert error.detail == "response too large"
    assert budget.requests == 1


def test_body_exactly_at_the_cap_is_accepted() -> None:
    handler = respond(body=b"x" * SMALL_CAP)
    assert make_fetcher(handler).get(f"https://{HOST}/").bytes_read == SMALL_CAP


def test_endless_body_stops_at_the_cap() -> None:
    produced = itertools.count()

    def endless() -> Iterator[bytes]:
        while True:
            next(produced)
            yield b"y" * 100

    handler = Recorder(lambda: httpx.Response(200, headers={"Content-Type": "text/html"}, content=endless()))
    budget = RunBudget(Limits(), clock=lambda: 0.0)
    error = fetch_error(make_fetcher(handler, budget=budget))
    assert error.reason == Reason.UNSUPPORTED
    assert next(produced) <= SMALL_CAP // 100 + 2
    assert budget.bytes <= SMALL_CAP + 100


def test_slow_body_stops_after_sixty_seconds() -> None:
    now = [0.0]

    def slow() -> Iterator[bytes]:
        while True:
            now[0] += 25.0
            yield b"z"

    handler = Recorder(lambda: httpx.Response(200, headers={"Content-Type": "text/html"}, content=slow()))
    budget = RunBudget(Limits(), clock=lambda: 0.0)
    error = fetch_error(make_fetcher(handler, budget=budget, clock=lambda: now[0]))
    assert error.reason == Reason.TIMED_OUT
    assert budget.requests == 1 + len(RETRY_WAITS)  # a time-out is tried again (T-501)


def test_connect_timeout_is_timed_out() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("too slow", request=request)

    budget = RunBudget(Limits(), clock=lambda: 0.0)
    fetcher = LiveFetcher(
        1,
        [HOST],
        budget,
        settings=settings(),
        resolver=fake_resolver(),
        transport=get_only_transport(handler),
        sleep=no_sleep,
        robots_cache=NoRobotsRules(),
        stop_check=never_stopped,
        counter=FakeCounter(),
    )
    assert fetch_error(fetcher).reason == Reason.TIMED_OUT
    assert budget.requests == 0


def test_connection_error_is_timed_out() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    fetcher = LiveFetcher(
        1,
        [HOST],
        RunBudget(Limits()),
        settings=settings(),
        resolver=fake_resolver(),
        transport=get_only_transport(handler),
        sleep=no_sleep,
        robots_cache=NoRobotsRules(),
        stop_check=never_stopped,
        counter=FakeCounter(),
    )
    assert fetch_error(fetcher).reason == Reason.TIMED_OUT


# --- status and content type --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (401, Reason.BLOCKED),
        (403, Reason.BLOCKED),
        (451, Reason.BLOCKED),
        (404, Reason.STRUCTURE_CHANGED),
        (410, Reason.STRUCTURE_CHANGED),
        (429, Reason.RATE_LIMITED),
        (500, Reason.SITE_ERROR),
        (503, Reason.SITE_ERROR),
        (599, Reason.SITE_ERROR),
        (418, Reason.UNSUPPORTED),
        (204, Reason.UNSUPPORTED),
    ],
)
def test_status_mapping(status: int, reason: Reason) -> None:
    budget = RunBudget(Limits(), clock=lambda: 0.0)
    error = fetch_error(make_fetcher(respond(status=status), budget=budget))
    assert error.reason == reason
    assert error.status == status
    # A 429 and a 5xx are tried again (T-501); every other status is final.
    retried = reason in (Reason.RATE_LIMITED, Reason.SITE_ERROR)
    assert budget.requests == (1 + len(RETRY_WAITS) if retried else 1)


def test_401_is_blocked_with_its_status() -> None:
    error = fetch_error(make_fetcher(respond(status=401)))
    assert (error.reason, error.status) == (Reason.BLOCKED, 401)


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirect_to_a_host_not_allowed_is_refused(status: int) -> None:
    headers = {"Location": "https://inside.example/", "Content-Type": "text/html"}
    handler = Recorder(lambda: httpx.Response(status, headers=headers))
    budget = RunBudget(Limits(), clock=lambda: 0.0)
    error = fetch_error(make_fetcher(handler, budget=budget))
    assert error.reason == Reason.VALIDATION_FAILED
    assert error.status == status
    assert len(handler.requests) == 1
    assert budget.requests == 1


def test_octet_stream_is_unsupported() -> None:
    error = fetch_error(make_fetcher(respond(content_type="application/octet-stream")))
    assert error.reason == Reason.UNSUPPORTED
    assert error.detail == "content type"


def test_missing_content_type_is_unsupported() -> None:
    assert fetch_error(make_fetcher(respond(content_type=None))).reason == Reason.UNSUPPORTED


@pytest.mark.parametrize(
    "content_type",
    [
        "application/ld+json",
        "text/html",
        "TEXT/HTML; charset=UTF-8",
        "application/xhtml+xml",
        "application/json",
        "text/plain",
        "application/xml",
        "text/xml",
    ],
)
def test_allowed_content_types(content_type: str) -> None:
    result = make_fetcher(respond(content_type=content_type, body=b"{}")).get(f"https://{HOST}/")
    assert result.content_type == content_type.split(";")[0].lower()


# --- budget and error details -------------------------------------------------------------------


def test_one_successful_get_charges_one_request() -> None:
    budget = RunBudget(Limits(), clock=lambda: 0.0)
    make_fetcher(respond(body=b"12345"), budget=budget).get(f"https://{HOST}/")
    assert budget.requests == 1
    assert budget.bytes == 5


def test_fetch_error_detail_is_scrubbed() -> None:
    error = FetchError(Reason.SITE_ERROR, "failed https://a.example/x?token=abc")
    assert "abc" not in error.detail
    assert "abc" not in str(error)
    assert error.status is None


def test_fetch_error_detail_is_cut_to_300_characters() -> None:
    error = FetchError(Reason.SITE_ERROR, "x" * 1000, 500)
    assert len(error.detail) <= 301
    assert error.status == 500


def test_only_get_is_offered() -> None:
    verbs = {"post", "put", "patch", "delete", "head", "options", "request", "send"}
    assert not verbs & {name.lower() for name in dir(LiveFetcher)}


# --- compressed responses -----------------------------------------------------------------------


class WatchedBody:
    """A response body that records whether anyone read from it."""

    def __init__(self, data: bytes):
        self.data = data
        self.was_read = False

    def __iter__(self) -> Iterator[bytes]:
        self.was_read = True
        yield self.data


def encoded_response(content_encoding: str | None, body: WatchedBody) -> Recorder:
    headers = {"Content-Type": "text/html"}
    if content_encoding is not None:
        headers["Content-Encoding"] = content_encoding
    return Recorder(lambda: httpx.Response(200, headers=headers, content=body))


@pytest.mark.parametrize("content_encoding", ["gzip", "GZIP", "br", "deflate", "gzip, br", "identity, gzip"])
def test_compressed_response_is_refused_before_the_body_is_read(content_encoding: str) -> None:
    body = WatchedBody(gzip.compress(b"<p>Hi</p>"))
    budget = RunBudget(Limits(), clock=lambda: 0.0)
    error = fetch_error(make_fetcher(encoded_response(content_encoding, body), budget=budget))
    assert error.reason == Reason.UNSUPPORTED
    assert error.detail == "compressed response refused"
    assert error.status == 200
    assert body.was_read is False
    assert (budget.requests, budget.bytes) == (1, 0)


def test_gzip_bomb_is_refused_before_reading() -> None:
    bomb = gzip.compress(b"\0" * (SMALL_CAP * 100))
    assert len(bomb) < SMALL_CAP  # small on the wire, far past the cap once unpacked
    body = WatchedBody(bomb)
    error = fetch_error(make_fetcher(encoded_response("gzip", body)))
    assert error.reason == Reason.UNSUPPORTED
    assert body.was_read is False


@pytest.mark.parametrize("content_encoding", ["identity", "Identity", "", None])
def test_identity_or_missing_content_encoding_is_accepted(content_encoding: str | None) -> None:
    body = WatchedBody(b"<p>Hi</p>")
    result = make_fetcher(encoded_response(content_encoding, body)).get(f"https://{HOST}/")
    assert result.text == "<p>Hi</p>"
    assert body.was_read is True
