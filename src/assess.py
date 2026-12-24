"""Look at a new site once, with no AI, and say whether the scraper can support it (REG-3, REG-4, SDD 12.2).

``assess_page`` is pure. ``assess_site`` asks for one page; the fetcher reads robots.txt itself. The page
and robots.txt are untrusted data: they are only read, never run or followed.
"""

import re
from typing import Any
from urllib.parse import urldefrag, urljoin, urlsplit

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from src.budget_run import RunBudget
from src.db import connection
from src.extract import parse_document
from src.fetch import Fetcher, FetchError, FetchResult, LiveFetcher
from src.models import Limits, Reason, SiteState
from src.netguard import host_allowed
from src.platforms import detect_platform
from src.robots import load_cached
from src.sites import get_site, set_site_state
from src.structured import find_job_postings
from src.textclean import html_to_text

# The request limit counts robots.txt and every redirect hop: robots.txt, the page, and up to five
# redirects. With less, a redirect would end as "limit reached" and never be reported.
_LIMITS = Limits(max_pages=1, max_requests=7, max_megabytes=10, max_seconds=60)

_JOB_WORD = re.compile(r"job|stelle|position|vacanc|opening|posting|requisition", re.IGNORECASE)
# The fetcher writes this text when it refuses a redirect (src/fetch.py).
_REDIRECT_DETAIL = "redirect to a host that is not allowed: "
_MAX_SITEMAPS = 5
_MIN_TEXT_CHARS = 200

_ROBOTS_REASON = "The site's robots.txt does not allow automated reading of this page."
_LOGIN_REASON = "The page needs a login."
_REFUSED_REASON = "The site refuses automated readers."
_BROWSER_REASON = "The page shows its jobs only with a browser. Release 1 reads plain pages only."


class Assessment(BaseModel):
    reachable: bool = False
    allowed: bool = True
    platform: str | None = None
    structured_data: bool = False
    sitemaps: list[str] = []
    job_links: int = 0
    sample_job_url: str | None = None
    needs_login: bool = False
    needs_browser: bool = False
    redirect_host: str | None = None
    supported: bool = False
    reason: str | None = None  # one plain sentence when not supported


def job_like_links(doc: Any, base_url: str, allowed_hosts: list[str]) -> list[str]:
    """Links to approved hosts whose path has a job word, unique and in page order.

    A link to the page's own path (a "next page" link, an anchor) is not one.
    """
    own_path = urlsplit(base_url).path.rstrip("/")
    links: dict[str, None] = {}  # keeps the order
    for anchor in doc.iter("a"):
        href = (anchor.get("href") or "").strip()
        if not href:
            continue
        try:
            url = urldefrag(urljoin(base_url, href)).url
            parts = urlsplit(url)
            host = parts.hostname
        except ValueError:  # not a URL, such as "http://["
            continue
        if parts.scheme not in ("http", "https") or not host or not host_allowed(host, allowed_hosts):
            continue
        if parts.path.rstrip("/") != own_path and _JOB_WORD.search(parts.path):
            links[url] = None
    return list(links)


def _failure(error: FetchError) -> Assessment:
    if error.reason == Reason.ROBOTS_DISALLOWED:
        return Assessment(allowed=False, reason=_ROBOTS_REASON)
    if error.reason == Reason.BLOCKED:
        if error.status == 401:
            return Assessment(needs_login=True, reason=_LOGIN_REASON)
        return Assessment(reason=_REFUSED_REASON)
    if error.reason == Reason.VALIDATION_FAILED and error.detail.startswith(_REDIRECT_DETAIL):
        host = error.detail.removeprefix(_REDIRECT_DETAIL)
        reason = f"The page redirects to {host}. Approve that host and try again."
        return Assessment(redirect_host=host, reason=reason)
    return Assessment(reason=f"The page could not be read ({error.reason.value}).")


def _sitemaps(robots_body: str) -> list[str]:
    found: list[str] = []
    for line in robots_body.splitlines():
        name, _, value = line.strip().lstrip("\ufeff").partition(":")
        words = value.split()
        if name.strip().lower() == "sitemap" and words:
            found.append(words[0])
    return found[:_MAX_SITEMAPS]


def assess_page(
    url: str,
    page: FetchResult | None,
    error: FetchError | None,
    allowed_hosts: list[str],
    robots_body: str = "",
) -> Assessment:
    """Judge one fetched page, or the error the fetch gave. Makes no request."""
    if error is not None:
        return _failure(error)
    if page is None:
        raise ValueError("a page or an error is needed")

    is_json = page.content_type == "application/json" or page.content_type.endswith("+json")
    doc = None
    if not is_json:
        try:
            doc = parse_document(page.text, "html")
        except ValueError:  # empty or unreadable: there is nothing to find on it
            pass

    links = [] if doc is None else job_like_links(doc, page.url, allowed_hosts)
    structured_data = bool(find_job_postings(page.text))
    has_password = doc is not None and any(
        (field.get("type") or "").strip().lower() == "password" for field in doc.iter("input")
    )
    needs_login = has_password and not links
    needs_browser = (
        doc is not None
        and not links
        and not structured_data
        and next(doc.iter("script"), None) is not None
        and len(html_to_text(page.text)) < _MIN_TEXT_CHARS
    )
    reason = _LOGIN_REASON if needs_login else _BROWSER_REASON if needs_browser else None

    return Assessment(
        reachable=True,
        platform=detect_platform(url, page.text),
        structured_data=structured_data,
        sitemaps=_sitemaps(robots_body),
        job_links=len(links),
        sample_job_url=links[0] if links else None,
        needs_login=needs_login,
        needs_browser=needs_browser,
        supported=reason is None,
        reason=reason,
    )


def assess_site(site_id: int, fetcher: Fetcher | None = None) -> tuple[Assessment, FetchResult | None]:
    """Fetch the site's URL once, store the assessment, and set the site's state when it is not supported."""
    site = get_site(site_id)
    if site is None:
        raise ValueError("site not found")
    if fetcher is None:
        fetcher = LiveFetcher(site_id, site["allowed_hosts"], RunBudget(_LIMITS))

    page: FetchResult | None = None
    error: FetchError | None = None
    try:
        page = fetcher.get(site["url"])
    except FetchError as exc:
        error = exc

    robots = load_cached(urlsplit(site["url"]).hostname.rstrip("."))
    # Only a 200 answer is a robots.txt: the body of an error page is not.
    robots_body = (robots["body"] or "") if robots is not None and robots["status"] == 200 else ""
    assessment = assess_page(site["url"], page, error, site["allowed_hosts"], robots_body)

    with connection() as conn:
        conn.execute(
            "UPDATE sites SET assessment = %s, updated_at = now() WHERE id = %s",
            (Jsonb(assessment.model_dump()), site_id),
        )
    if assessment.redirect_host:
        # The user can approve the host and try again, so the site is not given up on.
        set_site_state(site_id, SiteState.REGISTERED, assessment.reason)
    elif not assessment.supported:
        set_site_state(site_id, SiteState.UNSUPPORTED, assessment.reason)
    return assessment, page
