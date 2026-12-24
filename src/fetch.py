"""The one door to websites (SDD 6). Only this module opens a connection to a site.

``LiveFetcher.get`` checks the URL and the host, looks the host up once, and connects to that checked
address only. It sends ``GET`` with three headers (``Host``, ``User-Agent``, ``Accept``), no cookies and
no proxy, reads a capped amount in a capped time, and reports every problem as a ``FetchError`` with a
fixed reason. Before every request, and again for every redirect hop, the URL, the host, robots.txt and
the address are all checked again (T-107). Before every request, robots.txt and each hop included, the
stop switches, the daily cap and the spacing to the site are checked (T-108). A time-out, a 5xx answer or
a 429 is tried again up to three times, politely; robots.txt is never tried again (T-501, SDD 6.6).
"""

import codecs
import email.utils
import time
from collections.abc import Callable
from datetime import UTC
from typing import Literal, Protocol
from urllib.parse import urljoin

import httpx
from pydantic import BaseModel

from src.budget_run import RunBudget
from src.config import Settings, get_settings
from src.fetch_state import (
    DatabaseFetchCounter,
    DatabaseRobotsCache,
    PaceSlot,
    database_stop_check,
    pace_slot,
)
from src.logsafe import scrub
from src.models import Reason
from src.netguard import Resolver, Target, host_allowed, parse_target, pinned_url, resolve_public
from src.robots import allowed, robots_url

USER_AGENT_NAME = "JobScraper/0.1"
MAX_READ_SECONDS = 60.0

ACCEPT_HEADERS = {
    "html": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
    "json": "application/json",
}
ALLOWED_CONTENT_TYPES = frozenset(
    {"text/html", "application/xhtml+xml", "application/json", "text/plain", "application/xml", "text/xml"}
)
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})

# SDD 6.6. The waits before the first, second and third retry; there are never more than three.
RETRY_WAITS = (2.0, 8.0, 30.0)
# A Retry-After up to this many seconds replaces the normal wait. A longer one ends the request.
MAX_RETRY_AFTER_SECONDS = 120.0
# Only answers with these statuses may carry a Retry-After that is obeyed.
_RETRY_AFTER_STATUSES = frozenset({429, 503})

# SDD 6.4. A status that is not 200 and not listed here gives ``unsupported``.
_STATUS_REASONS = {
    401: Reason.BLOCKED,
    403: Reason.BLOCKED,
    451: Reason.BLOCKED,
    404: Reason.STRUCTURE_CHANGED,
    410: Reason.STRUCTURE_CHANGED,
    429: Reason.RATE_LIMITED,
}


class FetchResult(BaseModel):
    url: str  # final URL after redirects
    status: int
    content_type: str  # lower case, without parameters
    text: str
    bytes_read: int


class FetchError(Exception):
    """A fetch that did not succeed, with one of the fixed reasons (SDD 4.2)."""

    def __init__(
        self, reason: Reason, detail: str, status: int | None = None, retry_after: float | None = None
    ):
        self.reason = reason
        self.detail = scrub(detail, 300)
        self.status = status
        self.retry_after = retry_after  # seconds the site asked us to wait (429 or 503), when it said
        super().__init__(f"{reason.value}: {self.detail}")


class Fetcher(Protocol):
    budget: RunBudget | None  # a run hands its budget to a test fetcher that has none

    def get(self, url: str, accept: Literal["html", "json"] = "html") -> FetchResult: ...


def content_type_allowed(content_type: str) -> bool:
    return content_type in ALLOWED_CONTENT_TYPES or content_type.endswith("+json")


def _status_reason(status: int) -> Reason:
    if 500 <= status <= 599:
        return Reason.SITE_ERROR
    return _STATUS_REASONS.get(status, Reason.UNSUPPORTED)


def _retry_after_seconds(value: str, now: float) -> float | None:
    """A Retry-After value in seconds: a whole number of seconds, or an HTTP date measured from ``now``.

    ``now`` is wall-clock time (seconds since 1970). A date in the past means no wait. None when the value
    is neither.
    """
    value = value.strip()
    if value.isascii() and value.isdigit():
        return float(int(value))
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:  # "-0000" in the date: HTTP dates are always GMT
        when = when.replace(tzinfo=UTC)
    return max(0.0, when.timestamp() - now)


def _contact_ok(contact: str) -> bool:
    """The contact goes into a header: printable ASCII only, so it can never break the request."""
    return contact.isascii() and contact.isprintable()


def _identity_encoding(content_encoding: str) -> bool:
    """True when the body is not compressed: no Content-Encoding, or only "identity"."""
    return all(part.strip().lower() in ("", "identity") for part in content_encoding.split(","))


def _decode(body: bytes, charset: str | None) -> str:
    encoding = "utf-8"
    if charset:
        try:
            encoding = codecs.lookup(charset).name
        except LookupError:
            encoding = "utf-8"
    return body.decode(encoding, errors="replace")


class RobotsCache(Protocol):
    def load(self, host: str) -> dict | None: ...

    def save(self, host: str, status: int, body: str) -> None: ...


class RequestCounter(Protocol):
    def count_today(self) -> int: ...

    def add_one(self) -> None: ...


# A robots.txt fetch that failed in one of these ways counts as status 0: nothing is allowed for this
# run. It is kept in memory only, never saved. Any other failure (a refused URL or address, a missing
# contact) is raised as it is and not recorded.
_ROBOTS_RECORDED_FAILURES = frozenset({Reason.TIMED_OUT, Reason.UNSUPPORTED})


class LiveFetcher:
    """The real fetcher. Sends ``GET`` only; it has no method for any other verb."""

    def __init__(
        self,
        site_id: int,
        allowed_hosts: list[str],
        budget: RunBudget,
        *,
        settings: Settings | None = None,
        resolver: Resolver | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        robots_cache: RobotsCache | None = None,
        stop_check: Callable[[], bool] | None = None,
        counter: RequestCounter | None = None,
    ):
        self.site_id = site_id
        self.allowed_hosts = list(allowed_hosts)
        self.budget = budget
        self._settings = settings if settings is not None else get_settings()
        self._resolver = resolver
        self._transport = transport
        self._sleep = sleep
        self._clock = clock
        self._wall_clock = wall_clock  # only to read a Retry-After that is an HTTP date
        self._robots_cache: RobotsCache = robots_cache if robots_cache is not None else DatabaseRobotsCache()
        self._robots_rows: dict[str, dict] = {}  # host -> row, so robots.txt is looked up once per run
        self._stop_check = stop_check if stop_check is not None else database_stop_check(site_id)
        self._counter: RequestCounter = counter if counter is not None else DatabaseFetchCounter(site_id)

    def _check_stop(self) -> None:
        """Step 1: the service-wide stop and the site's stop are both off (SDD 13.5)."""
        if self._stop_check():
            raise FetchError(Reason.KILL_SWITCH, "collection is stopped")

    def _check_budget(self) -> None:
        """Step 2: the run budget is not exhausted."""
        limit = self.budget.exhausted()
        if limit is not None:
            raise FetchError(Reason.LIMIT_REACHED, limit)

    def _wait_turn(self, slot: PaceSlot) -> None:
        """Steps 1, 6 and 7, before every request. The caller holds ``slot.lock``."""
        self._check_stop()
        if self._counter.count_today() >= self._settings.scraper_daily_request_cap:
            raise FetchError(Reason.RATE_LIMITED, "daily request cap reached")
        if slot.last_start is not None:
            # Measured from when the last request to this site started, by any fetcher in this process.
            wait = self._settings.scraper_min_interval_seconds - (self._clock() - slot.last_start)
            if wait > 0:
                self._sleep(wait)

    def _check_target(self, url: str, redirect_status: int | None) -> Target:
        """Steps 3 and 4 for one URL. ``redirect_status`` is set when the URL came from a redirect."""
        try:
            target = parse_target(url)
        except ValueError as exc:
            raise FetchError(Reason.VALIDATION_FAILED, str(exc), redirect_status) from exc
        if not host_allowed(target.host, self.allowed_hosts):
            if redirect_status is None:
                raise FetchError(Reason.VALIDATION_FAILED, "host not allowed")
            # T-405 reads the host name from this detail.
            detail = f"redirect to a host that is not allowed: {target.host}"
            raise FetchError(Reason.VALIDATION_FAILED, detail, redirect_status)
        return target

    def _robots_row(self, target: Target) -> dict:
        """The robots.txt answer for the target's host: from memory, the cache, or one fresh request."""
        row = self._robots_rows.get(target.host)
        if row is not None:
            return row
        row = self._robots_cache.load(target.host)
        if row is None:
            # robots.txt itself is not checked against robots.txt, and its redirects are not followed:
            # a redirect status is "any other status", so nothing is allowed.
            try:
                status, _headers, text, _bytes_read = self._request_once(
                    robots_url(target.scheme, target.host), "html"
                )
            except FetchError as exc:
                if exc.reason not in _ROBOTS_RECORDED_FAILURES:
                    raise
                # SDD 6.5: a time-out means nothing is allowed for this run only. It is kept in memory
                # on this fetcher and not saved, so the next run asks for robots.txt again.
                status, text = 0, ""
            else:
                self._robots_cache.save(target.host, status, text)
            row = {"host": target.host, "status": status, "body": text}
        self._robots_rows[target.host] = row
        return row

    def _check_robots(self, target: Target, url: str) -> None:
        """Step 5: robots.txt for the host must allow this URL for agent ``JobScraper``."""
        row = self._robots_row(target)
        if not allowed(row["status"], row["body"] or "", url):
            raise FetchError(Reason.ROBOTS_DISALLOWED, "robots.txt does not allow this path")

    def _request_once(self, url: str, accept: Literal["html", "json"]) -> tuple[int, dict, str, int]:
        """One GET to a checked address (steps 3, 4 and 6 to 10). Returns status, headers, text, bytes read.

        Raises nothing for any status: only for a refused URL, a time-out, a connection error, a
        compressed body or a body that is too large. Header names in the returned dict are lower case.
        """
        settings = self._settings

        try:
            target = parse_target(url)
        except ValueError as exc:
            raise FetchError(Reason.VALIDATION_FAILED, str(exc)) from exc

        if not host_allowed(target.host, self.allowed_hosts):
            raise FetchError(Reason.VALIDATION_FAILED, "host not allowed")

        contact = (settings.scraper_contact or "").strip()
        if not contact:
            raise FetchError(Reason.VALIDATION_FAILED, "SCRAPER_CONTACT is not set")
        if not _contact_ok(contact):
            raise FetchError(Reason.VALIDATION_FAILED, "SCRAPER_CONTACT is not valid")

        headers = {
            "Host": target.host,
            "User-Agent": f"{USER_AGENT_NAME} (+{contact})",
            "Accept": ACCEPT_HEADERS[accept],
        }
        extensions = {"sni_hostname": target.host} if target.scheme == "https" else {}
        timeout = httpx.Timeout(
            connect=settings.scraper_connect_timeout,
            read=settings.scraper_read_timeout,
            write=settings.scraper_read_timeout,
            pool=settings.scraper_connect_timeout,
        )
        max_bytes = settings.scraper_max_response_bytes

        got_response = False
        bytes_read = 0
        try:
            # The lock is held until the request starts, so two threads never go out closer together
            # than the spacing. The request is counted before it is sent, so none is ever sent
            # uncounted, and a request that then fails (a time-out too) still counts.
            slot = pace_slot(self.site_id, self._clock)
            with slot.lock:
                self._wait_turn(slot)
                try:
                    if self._resolver is None:
                        ip = resolve_public(target.host, target.port)
                    else:
                        ip = resolve_public(target.host, target.port, self._resolver)
                except ValueError as exc:
                    raise FetchError(Reason.VALIDATION_FAILED, str(exc)) from exc
                self._counter.add_one()
                started = slot.last_start = self._clock()
            # A new client for every request, made only once the address passed its check: a reused
            # connection would skip the address check (SDD 6.3), and a refused address makes no client.
            with httpx.Client(
                follow_redirects=False, transport=self._transport, timeout=timeout, trust_env=False
            ) as client:
                # httpx adds its own default headers. Remove them, so only the three above are sent.
                for name in list(client.headers.keys()):
                    del client.headers[name]
                with client.stream(
                    "GET", pinned_url(target, ip), headers=headers, extensions=extensions
                ) as response:
                    got_response = True
                    # No Accept-Encoding was sent, so compression was never asked for. Refuse it before
                    # reading a byte: unpacking could grow far past the size cap (a decompression bomb).
                    if not _identity_encoding(response.headers.get("Content-Encoding", "")):
                        status = response.status_code
                        raise FetchError(Reason.UNSUPPORTED, "compressed response refused", status)
                    chunks: list[bytes] = []
                    # No chunk size: each piece is checked as soon as it arrives, not after buffering.
                    for chunk in response.iter_bytes():
                        bytes_read += len(chunk)
                        if bytes_read > max_bytes:
                            raise FetchError(Reason.UNSUPPORTED, "response too large")
                        if self._clock() - started > MAX_READ_SECONDS:
                            raise FetchError(Reason.TIMED_OUT, "reading the response took too long")
                        chunks.append(chunk)
                    status = response.status_code
                    response_headers = {name.lower(): value for name, value in response.headers.items()}
                    charset = response.charset_encoding
        except httpx.TransportError as exc:  # includes httpx.TimeoutException
            raise FetchError(Reason.TIMED_OUT, f"{type(exc).__name__}: {exc}") from exc
        except httpx.DecodingError as exc:
            raise FetchError(Reason.UNSUPPORTED, "response could not be decoded") from exc
        finally:
            if got_response:
                self.budget.charge(bytes_read)

        return status, response_headers, _decode(b"".join(chunks), charset), bytes_read

    def _status_error(self, status: int, headers: dict) -> FetchError:
        """The error for a status that is neither 200 nor a redirect (SDD 6.4), with its Retry-After.

        Raises at once, never to be tried again, when a 429 or 503 asks for a wait that is too long or
        that cannot be read.
        """
        retry_after = None
        if status in _RETRY_AFTER_STATUSES and "retry-after" in headers:
            retry_after = _retry_after_seconds(headers["retry-after"], self._wall_clock())
            if retry_after is None or retry_after > MAX_RETRY_AFTER_SECONDS:
                raise FetchError(Reason.RATE_LIMITED, "the site asked for a long wait", status)
        return FetchError(_status_reason(status), f"status {status}", status, retry_after)

    def _request_with_retries(self, url: str, accept: Literal["html", "json"]) -> tuple[int, dict, str, int]:
        """Steps 6 to 12 for one URL, tried again after a passing problem (SDD 6.6).

        Returns a 200 or a redirect answer. Every other answer is raised as a ``FetchError``. Only a
        time-out, a 5xx and a 429 are tried again, at most three times. Every try goes through
        ``_request_once``, so it counts against the daily cap and the run budget, and keeps the spacing.
        """
        retries = 0
        while True:
            try:
                status, headers, text, bytes_read = self._request_once(url, accept)
            except FetchError as exc:
                # A refused URL or address, a daily cap, a compressed or oversized body: never again.
                if exc.reason != Reason.TIMED_OUT:
                    raise
                error = exc
            else:
                if status == 200 or status in REDIRECT_STATUSES:
                    return status, headers, text, bytes_read
                error = self._status_error(status, headers)
                if error.reason not in (Reason.SITE_ERROR, Reason.RATE_LIMITED):
                    raise error
            if retries >= len(RETRY_WAITS):
                raise error
            wait = error.retry_after if error.retry_after is not None else RETRY_WAITS[retries]
            retries += 1
            # The stop switches and the run budget are asked before the wait, so no wait is spent on a
            # try that cannot happen, and again after it, as they may have changed meanwhile.
            self._check_stop()
            self._check_budget()
            self._sleep(wait)
            self._check_stop()
            self._check_budget()

    def get(self, url: str, accept: Literal["html", "json"] = "html") -> FetchResult:
        max_redirects = self._settings.scraper_max_redirects
        redirect_status: int | None = None  # the status of the redirect that led to ``url``
        hops = 0
        while True:
            self._check_stop()
            self._check_budget()

            # Every hop starts again from the scheme: host allowed, robots.txt, then the address.
            target = self._check_target(url, redirect_status)
            self._check_robots(target, url)
            status, headers, text, bytes_read = self._request_with_retries(url, accept)

            if status not in REDIRECT_STATUSES:
                break
            location = headers.get("location", "").strip()
            if not location:
                raise FetchError(Reason.VALIDATION_FAILED, "redirect without location", status)
            if hops >= max_redirects:
                raise FetchError(Reason.VALIDATION_FAILED, "too many redirects", status)
            try:
                url = urljoin(url, location)
            except ValueError as exc:
                raise FetchError(Reason.VALIDATION_FAILED, "redirect location is not valid", status) from exc
            redirect_status = status
            hops += 1

        # ``_request_with_retries`` raised for every status but 200 and a redirect.
        content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if not content_type_allowed(content_type):
            raise FetchError(Reason.UNSUPPORTED, "content type", status)

        return FetchResult(
            url=url,
            status=status,
            content_type=content_type,
            text=text,
            bytes_read=bytes_read,
        )


# --- Recorded pages, for tests and replay (SDD 6.1, 18). Nothing below opens a connection. ---
# The imports sit here so that this block stands on its own.

import json  # noqa: E402
from pathlib import Path  # noqa: E402


class RecordedFetcher:
    """Answers from saved pages instead of the network (RCP-7)."""

    def __init__(self, pages: dict[str, tuple[str, str]], budget: RunBudget | None = None):
        self._pages = dict(pages)  # url -> (content_type, body)
        self.budget = budget
        self.requested: list[str] = []

    @classmethod
    def from_directory(cls, directory: Path, budget: RunBudget | None = None) -> "RecordedFetcher":
        """Load the pages that ``pages.json`` in the directory lists."""
        entries = json.loads((directory / "pages.json").read_text(encoding="utf-8"))
        pages = {
            entry["url"]: (entry["content_type"], (directory / entry["file"]).read_text(encoding="utf-8"))
            for entry in entries
        }
        return cls(pages, budget)

    def get(self, url: str, accept: Literal["html", "json"] = "html") -> FetchResult:
        self.requested.append(url)
        if self.budget is not None:
            limit = self.budget.exhausted()
            if limit is not None:
                raise FetchError(Reason.LIMIT_REACHED, limit)

        page = self._pages.get(url)
        if page is None:
            # An unknown page is still a request that was made, as a 404 is for the real fetcher.
            if self.budget is not None:
                self.budget.charge(0)
            raise FetchError(Reason.STRUCTURE_CHANGED, "not recorded", status=404)

        content_type, body = page
        if self.budget is not None:
            self.budget.charge(len(body))
        return FetchResult(url=url, status=200, content_type=content_type, text=body, bytes_read=len(body))
