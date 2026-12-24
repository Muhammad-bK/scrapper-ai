"""Safety check on real connections (E-05; SEC-2, SEC-3, SEC-4; SDD 6.3).

Every test here is marked ``live``: a plain ``uv run pytest`` skips them. The owner starts them with
``uv run pytest -m live tests/test_live_safety.py``, with ``SCRAPER_CONTACT`` set. The only host they
reach is ``example.com``, the address reserved for examples. A full run makes 8 requests, robots.txt
included; a guard in the recording client refuses an eleventh.
"""

import ipaddress
import socket
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest

from src.budget_run import RunBudget
from src.config import Settings, get_settings, reset_settings_cache
from src.fetch import FetchError, LiveFetcher
from src.models import Limits, Reason
from src.netguard import parse_target, pinned_url, resolve_public
from src.sites import create_site

pytestmark = pytest.mark.live

HOST = "example.com"
URL = f"https://{HOST}/"
PLAIN_URL = f"http://{HOST}/"
INTERVAL_SECONDS = 2.0
MAX_REQUESTS = 10
SMALL_CAP = 100


class MemoryRobotsCache:
    """robots.txt answers kept for the whole file, so it is asked for once and not once per test."""

    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    def load(self, host: str) -> dict | None:
        return self.rows.get(host)

    def save(self, host: str, status: int, body: str) -> None:
        self.rows[host] = {"host": host, "status": status, "body": body}


ROBOTS = MemoryRobotsCache()
SENT: list[str] = []  # every request of the whole file, for the cap of 10


class Recorder:
    """What the clients of one test were asked to do."""

    def __init__(self) -> None:
        self.clients = 0
        self.requests: list[dict[str, Any]] = []
        self.chunks: list[int] = []  # sizes of the body pieces handed to the fetcher


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    """Wrap ``httpx.Client``. The real client and the real network stack still do the work."""
    record = Recorder()

    class RecordingClient(httpx.Client):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            record.clients += 1

        @contextmanager
        def stream(self, method: str, url: str, **kwargs: Any) -> Iterator[httpx.Response]:
            headers = dict(kwargs.get("headers") or {})
            assert headers.get("Host") == HOST, "these tests reach no other host"
            assert len(SENT) < MAX_REQUESTS, "this file may make at most 10 requests"
            SENT.append(url)
            record.requests.append(
                {"url": url, "headers": headers, "extensions": dict(kwargs.get("extensions") or {})}
            )
            with super().stream(method, url, **kwargs) as response:
                original = response.iter_bytes

                def iter_bytes(*args: Any, **kw: Any) -> Iterator[bytes]:
                    for chunk in original(*args, **kw):
                        record.chunks.append(len(chunk))
                        yield chunk

                response.iter_bytes = iter_bytes
                yield response

    monkeypatch.setattr(httpx, "Client", RecordingClient)
    return record


@pytest.fixture
def site(db: str) -> int:
    if not (get_settings().scraper_contact or "").strip():
        pytest.fail("set SCRAPER_CONTACT before running the live tests")
    return create_site(URL, "Example", [HOST])


def _settings() -> Settings:
    """The environment's settings, with the normal spacing whatever the environment says."""
    return get_settings().model_copy(update={"scraper_min_interval_seconds": INTERVAL_SECONDS})


def _fetcher(site_id: int, **kwargs: Any) -> LiveFetcher:
    kwargs.setdefault("robots_cache", ROBOTS)
    return LiveFetcher(site_id, [HOST], RunBudget(Limits()), settings=_settings(), **kwargs)


def _assert_pinned(request: dict[str, Any]) -> None:
    address = urlsplit(request["url"]).hostname
    assert address is not None
    ipaddress.ip_address(address)  # raises if the request was given a name
    assert request["headers"]["Host"] == HOST


def test_normal_get(site: int, recorder: Recorder) -> None:
    result = _fetcher(site).get(URL)

    assert result.status == 200
    assert "Example Domain" in result.text


def test_request_goes_to_a_numeric_address(site: int, recorder: Recorder) -> None:
    _fetcher(site).get(URL)

    assert recorder.requests
    for request in recorder.requests:
        _assert_pinned(request)
        assert request["extensions"]["sni_hostname"] == HOST


def test_new_client_per_request(site: int, recorder: Recorder) -> None:
    fetcher = _fetcher(site)
    fetcher.get(URL)
    after_first = recorder.clients
    fetcher.get(URL)

    # The first call may also ask for robots.txt, so count what the second call alone added.
    assert after_first >= 1
    assert recorder.clients == after_first + 1
    assert recorder.clients == len(recorder.requests)


def test_certificate_is_checked_against_the_host_name(site: int, recorder: Recorder) -> None:
    target = parse_target(URL)
    address = resolve_public(target.host, target.port)

    time.sleep(INTERVAL_SECONDS)  # this request does not go through the fetcher, so it waits here
    with httpx.Client(follow_redirects=False, trust_env=False, timeout=20) as client:
        with pytest.raises(httpx.ConnectError):
            with client.stream(
                "GET",
                pinned_url(target, address),
                headers={"Host": HOST},
                extensions={"sni_hostname": "wrong.example"},
            ):
                pass
    time.sleep(INTERVAL_SECONDS)


def _assert_refused_without_a_client(site_id: int, recorder: Recorder, addresses: list[str]) -> None:
    def resolver(host: str, port: int, **kwargs: Any) -> list[tuple]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in addresses]

    # robots.txt is answered here, so these two tests never touch the network.
    robots = MemoryRobotsCache()
    robots.save(HOST, 404, "")

    with pytest.raises(FetchError) as error:
        _fetcher(site_id, resolver=resolver, robots_cache=robots).get(URL)

    assert error.value.reason == Reason.VALIDATION_FAILED
    assert recorder.requests == []
    assert recorder.clients == 0


def test_loopback_answer_is_refused(site: int, recorder: Recorder) -> None:
    _assert_refused_without_a_client(site, recorder, ["127.0.0.1"])


def test_public_and_private_answer_is_refused(site: int, recorder: Recorder) -> None:
    _assert_refused_without_a_client(site, recorder, ["93.184.216.34", "10.0.0.1"])


def test_plain_http(site: int, recorder: Recorder) -> None:
    result = _fetcher(site).get(PLAIN_URL)

    assert result.status == 200
    page_request = recorder.requests[-1]
    assert page_request["url"].startswith("http://")
    _assert_pinned(page_request)


def test_small_size_cap_stops_reading(
    site: int, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    if ROBOTS.load(HOST) is None:  # run on its own: robots.txt must not be read under the small cap
        _fetcher(site).get(URL)
        recorder.chunks.clear()
    monkeypatch.setenv("SCRAPER_MAX_RESPONSE_BYTES", str(SMALL_CAP))
    reset_settings_cache()
    fetcher = _fetcher(site)

    with pytest.raises(FetchError) as error:
        fetcher.get(URL)

    assert error.value.reason == Reason.UNSUPPORTED
    assert error.value.detail == "response too large"
    # Nothing more was read after the piece that crossed the cap. A small page can come in one piece.
    assert sum(recorder.chunks) > SMALL_CAP
    assert sum(recorder.chunks[:-1]) <= SMALL_CAP
    assert fetcher.budget.bytes == sum(recorder.chunks)
