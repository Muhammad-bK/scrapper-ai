"""The one door to websites (SDD 6). Only this module opens a connection to a site.

``LiveFetcher.get`` checks the URL and the host, looks the host up once, and connects to that checked
address only. It sends ``GET`` with three headers (``Host``, ``User-Agent``, ``Accept``), no cookies and
no proxy, reads a capped amount in a capped time, and reports every problem as a ``FetchError`` with a
fixed reason. Redirects and robots.txt come in T-107; pacing, the daily cap and the stop switches in T-108.
"""

import codecs
import time
from collections.abc import Callable
from typing import Literal, Protocol

import httpx
from pydantic import BaseModel

from src.budget_run import RunBudget
from src.config import Settings, get_settings
from src.logsafe import scrub
from src.models import Reason
from src.netguard import Resolver, host_allowed, parse_target, pinned_url, resolve_public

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

    def __init__(self, reason: Reason, detail: str, status: int | None = None):
        self.reason = reason
        self.detail = scrub(detail, 300)
        self.status = status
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
    ):
        self.site_id = site_id
        self.allowed_hosts = list(allowed_hosts)
        self.budget = budget
        self._settings = settings if settings is not None else get_settings()
        self._resolver = resolver
        self._transport = transport
        self._sleep = sleep
        self._clock = clock

    def get(self, url: str, accept: Literal["html", "json"] = "html") -> FetchResult:
        settings = self._settings

        limit = self.budget.exhausted()
        if limit is not None:
            raise FetchError(Reason.LIMIT_REACHED, limit)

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

        try:
            if self._resolver is None:
                ip = resolve_public(target.host, target.port)
            else:
                ip = resolve_public(target.host, target.port, self._resolver)
        except ValueError as exc:
            raise FetchError(Reason.VALIDATION_FAILED, str(exc)) from exc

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
            # A new client for every request: a reused connection would skip the address check (SDD 6.3).
            with httpx.Client(
                follow_redirects=False, transport=self._transport, timeout=timeout, trust_env=False
            ) as client:
                # httpx adds its own default headers. Remove them, so only the three above are sent.
                for name in list(client.headers.keys()):
                    del client.headers[name]
                started = self._clock()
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
                    raw_content_type = response.headers.get("Content-Type", "")
                    charset = response.charset_encoding
        except httpx.TransportError as exc:  # includes httpx.TimeoutException
            raise FetchError(Reason.TIMED_OUT, f"{type(exc).__name__}: {exc}") from exc
        except httpx.DecodingError as exc:
            raise FetchError(Reason.UNSUPPORTED, "response could not be decoded") from exc
        finally:
            if got_response:
                self.budget.charge(bytes_read)

        if status in REDIRECT_STATUSES:
            raise FetchError(Reason.VALIDATION_FAILED, "redirects are not followed yet", status)
        if status != 200:
            raise FetchError(_status_reason(status), f"status {status}", status)

        content_type = raw_content_type.split(";", 1)[0].strip().lower()
        if not content_type_allowed(content_type):
            raise FetchError(Reason.UNSUPPORTED, "content type", status)

        return FetchResult(
            url=url,
            status=status,
            content_type=content_type,
            text=_decode(b"".join(chunks), charset),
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
