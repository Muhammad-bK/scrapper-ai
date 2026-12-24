"""Recorded pages: the pages a recipe was approved on, scrubbed and kept for replay (RCP-7, SEC-8).

A page is untrusted data. It is scrubbed by cutting spans out of the text, not by parsing and writing it
again, so that every link stays exactly as the site wrote it and a replay reads what the run read.
"""

import hashlib
import re
from html import unescape
from typing import Literal

from src.budget_run import RunBudget
from src.db import connection
from src.fetch import Fetcher, FetchResult, RecordedFetcher

_MAX_PAGES = 12
_MAX_CHARS = 1_000_000
_HTML_TYPES = frozenset({"text/html", "application/xhtml+xml"})
_RAW_TEXT = frozenset({"style", "textarea", "title", "xmp"})  # their content is text, not markup

_MARKUP = re.compile(
    r"<(?:(?P<comment>!--)|(?P<bogus>[!?]|/(?![a-zA-Z]))|(?P<end>/?)(?P<name>[a-zA-Z][^\s/>]*))"
)
_COMMENT_END = re.compile(r"--!?>")
_ATTRIBUTE = re.compile(
    r"""[\s/]*(?P<name>[^\s/>][^\s/>=]*)(?:\s*=\s*(?P<value>"[^"]*(?:"|$)|'[^']*(?:'|$)|[^\s>]+))?"""
)
_TAG_END = re.compile(r"[\s/]*>")
_SCRIPT_MARK = re.compile(r"<!--|-->|<(/?)script(?=[\s/>])", re.IGNORECASE)


class RecordingFetcher:
    """Wraps another fetcher and remembers every page it returned."""

    def __init__(self, inner: Fetcher):
        self._inner = inner
        self.pages: list[tuple[str, str, str]] = []  # (url, content_type, body), in order

    @property
    def budget(self) -> RunBudget | None:
        return self._inner.budget

    @budget.setter
    def budget(self, budget: RunBudget | None) -> None:
        self._inner.budget = budget

    def get(self, url: str, accept: Literal["html", "json"] = "html") -> FetchResult:
        result = self._inner.get(url, accept)
        self.pages.append((url, result.content_type, result.text))
        return result


def url_hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def url_shown(url: str) -> str:
    """The URL without its query string and fragment, safe to show."""
    return url.partition("#")[0].partition("?")[0]


def scrub_page(body: str, content_type: str) -> str:
    """Drop scripts, comments, hidden values and token tags from HTML, and cut every page to size."""
    if content_type.split(";")[0].strip().lower() in _HTML_TYPES:
        body = _scrub_html(body)
    return body[:_MAX_CHARS]


def _scrub_html(html: str) -> str:
    kept: list[str] = []
    copied = 0  # everything before this is already kept or dropped
    position = 0
    unclosed: set[str] = set()  # raw text tags with no end tag, so they are searched for only once

    def replace(start: int, end: int, new: str = "") -> None:
        nonlocal copied
        kept.append(html[copied:start])
        kept.append(new)
        copied = end

    while (found := _MARKUP.search(html, position)) is not None:
        start = found.start()
        if found["comment"]:
            position = _comment_end(html, found.end())
            replace(start, position)
            continue
        if found["bogus"]:  # <!x>, <?x> and </ x> are comments to a browser too
            close = html.find(">", found.end())
            position = len(html) if close < 0 else close + 1
            if html[start : start + 9].lower() != "<!doctype":
                replace(start, position)
            continue

        name = found["name"].lower()
        attributes: list[re.Match] = []
        position = found.end()
        while (attribute := _ATTRIBUTE.match(html, position)) is not None:
            attributes.append(attribute)
            position = attribute.end()
        close = _TAG_END.match(html, position)
        if close is None:  # the page ends inside this tag, and a browser ignores such a tag
            replace(start, len(html))
            break
        position = close.end()
        if found["end"]:
            continue

        values: dict[str, str] = {}
        for attribute in attributes:
            values.setdefault(attribute["name"].lower(), _attribute_text(attribute["value"]))

        if name == "script":
            if not close[0].endswith("/>"):
                position = _script_end(html, position)
            if values.get("type", "").strip().lower() != "application/ld+json":
                replace(start, position)
        elif name == "meta":
            meta_name = values.get("name", "").lower()
            if "csrf" in meta_name or "token" in meta_name:
                replace(start, position)
        elif name == "input" and values.get("type", "").strip().lower() == "hidden":
            for attribute in attributes:
                if attribute["name"].lower() == "value" and attribute["value"] is not None:
                    replace(attribute.start("value"), attribute.end("value"), '""')
        elif name in _RAW_TEXT and name not in unclosed:
            end_tag = re.compile(rf"</{name}(?=[\s/>])", re.IGNORECASE).search(html, position)
            if end_tag is None:
                unclosed.add(name)
            else:
                position = end_tag.start()

    kept.append(html[copied:])
    return "".join(kept)


def _attribute_text(value: str | None) -> str:
    if value is None:
        return ""
    if value[0] in "\"'":
        value = value[1:].removesuffix(value[0])
    return unescape(value)


def _comment_end(html: str, position: int) -> int:
    """Where the comment whose text starts at `position` stops."""
    for short in (">", "->"):  # <!--> and <!---> are whole comments
        if html.startswith(short, position):
            return position + len(short)
    end = _COMMENT_END.search(html, position)
    return len(html) if end is None else end.end()


def _script_end(html: str, position: int) -> int:
    """Where a script element stops, just after its end tag.

    As in browsers, a ``</script>`` that closes a ``<script>`` written inside ``<!--`` does not end it.
    """
    escaped = nested = False
    for mark in _SCRIPT_MARK.finditer(html, position):
        if mark[0] == "<!--":
            escaped = True
        elif mark[0] == "-->":
            escaped = nested = False
        elif not mark[1]:
            nested = escaped
        elif nested:
            nested = False
        else:
            close = html.find(">", mark.end())
            return len(html) if close < 0 else close + 1
    return len(html)


def save_recorded_pages(recipe_id: int, pages: list[tuple[str, str, str, str]]) -> int:
    """Replace the recipe's recorded pages with these (url, role, content_type, body) ones."""
    first: dict[str, tuple[str, str, str, str]] = {}
    for page in pages:
        first.setdefault(page[0], page)
    chosen = list(first.values())[:_MAX_PAGES]

    with connection() as conn:
        conn.execute("DELETE FROM recorded_pages WHERE recipe_id = %s", (recipe_id,))
        for url, role, content_type, body in chosen:
            conn.execute(
                """
                INSERT INTO recorded_pages (recipe_id, url_hash, url_shown, role, content_type, body)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    recipe_id,
                    url_hash(url),
                    url_shown(url),
                    role,
                    content_type,
                    # PostgreSQL text cannot hold a NUL character.
                    scrub_page(body.replace("\x00", ""), content_type),
                ),
            )
    return len(chosen)


class _PagesByHash(dict):
    """Saved pages keyed by URL hash, looked up by URL."""

    def get(self, url: str) -> tuple[str, str] | None:
        return super().get(url_hash(url))


class _ReplayFetcher(RecordedFetcher):
    """A recorded fetcher that knows its pages only by their URL hash."""

    def __init__(self, pages: dict[str, tuple[str, str]], budget: RunBudget | None):
        super().__init__({}, budget)
        self._pages = _PagesByHash(pages)


def replay_fetcher(recipe_id: int, budget: RunBudget | None = None) -> Fetcher:
    """A fetcher that answers from the recipe's recorded pages, never from the network."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT url_hash, content_type, body FROM recorded_pages WHERE recipe_id = %s", (recipe_id,)
        ).fetchall()
    return _ReplayFetcher({row["url_hash"]: (row["content_type"], row["body"]) for row in rows}, budget)
