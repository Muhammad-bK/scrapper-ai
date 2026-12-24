"""Applies one recipe rule to one piece of a page and gives one clean value back (SDD 5.4, 7.3).

The page is untrusted data. Recipe patterns run only through the `regex` library, with a time limit.
"""

import json
from datetime import date, datetime
from typing import Any, Literal
from urllib.parse import quote, urljoin

import lxml.html
import regex
from lxml import etree

from src.jsonpath import find
from src.models import DATE_FIELDS, Extractor, Marker
from src.textclean import clean_text, html_to_text, looks_like_html

_REGEX_SECONDS = 0.1
_DESCRIPTION_CHARS = 50_000
_FIELD_CHARS = 1_000


def parse_document(text: str, fmt: Literal["html", "json"]) -> Any:
    """An lxml element for HTML, plain data for JSON. ValueError when the text is empty or unreadable."""
    if not text.strip():
        raise ValueError(f"empty {fmt} document")
    if fmt == "json":
        try:
            return json.loads(text)
        except RecursionError as exc:
            raise ValueError("JSON document is nested too deeply") from exc
    # Bytes, because lxml refuses a str that declares its own encoding.
    # The HTML parser reads no DTD, so it resolves no external entity; no_network forbids loading one.
    parser = lxml.html.HTMLParser(encoding="utf-8", no_network=True, remove_comments=True, remove_pis=True)
    try:
        return lxml.html.fromstring(text.replace("\x00", "").encode("utf-8", "replace"), parser=parser)
    except etree.ParserError as exc:
        raise ValueError(f"unreadable html document: {exc}") from exc


def select_items(doc: Any, item: Extractor, fmt: str) -> list[Any]:
    """One node for each job on a list page."""
    return doc.cssselect(item.css) if fmt == "html" else find(doc, item.path)


def extract_value(
    node: Any, rule: Extractor, fmt: str, base_url: str, field: str | None = None
) -> str | None:
    """Select, read, regex, template, URL, date, clean and cap. None as soon as a step yields nothing."""
    if rule.main_text:
        raise ValueError("main_text is handled by the detail pass")
    read = _read_html if fmt == "html" else _read_json
    value = read(node, rule, base_url, field)

    if value and rule.regex is not None:
        value = _apply_regex(rule.regex, value)
    if value and rule.template is not None:
        value = rule.template.replace("{value}", quote(value, safe=""))
    if value and field == "url":
        value = _absolute(base_url, value)
    if value and field in DATE_FIELDS:
        value = _read_date(value.strip(), rule.date_format)
    if not value:
        return None
    max_chars = _DESCRIPTION_CHARS if field == "description" else _FIELD_CHARS
    return clean_text(value, max_chars) or None


def marker_present(doc: Any, raw_text: str, marker: Marker, fmt: str) -> bool:
    """Whether the page shows the marker. A marker that does not fit the format is absent."""
    if marker.text is not None:
        return marker.text.casefold() in raw_text.casefold()
    if marker.css is not None:
        return fmt == "html" and bool(doc.cssselect(marker.css))
    return fmt == "json" and any(value not in (None, "", [], {}) for value in find(doc, marker.path))


def iso_date_or_none(value: str) -> str | None:
    """The value itself when it is an ISO date or date-time, else None."""
    for parse in (date.fromisoformat, datetime.fromisoformat):
        try:
            parse(value)
        except ValueError:
            continue
        return value
    return None


def read_count(doc: Any, rule: Extractor, fmt: str) -> int | None:
    """The site's own job total: the digits of the value the rule reads."""
    value = extract_value(doc, rule, fmt, base_url="")
    digits = "".join(char for char in value or "" if char.isdecimal())
    return int(digits) if digits else None


def _read_html(node: Any, rule: Extractor, base_url: str, field: str | None) -> str | None:
    if rule.css is None:
        return None
    if rule.css == ":self":
        element = node
    else:
        matches = node.cssselect(rule.css)
        if not matches:
            return None
        element = matches[0]

    if rule.attr is not None:
        value = element.get(rule.attr, "").strip()
        if value and rule.attr in ("href", "src"):
            return _absolute(base_url, value)
        return value
    if field == "description":
        return html_to_text(lxml.html.tostring(element, encoding="unicode", with_tail=False))
    return " ".join(element.text_content().split())


def _read_json(node: Any, rule: Extractor, base_url: str, field: str | None) -> str | None:
    if rule.path is None:
        return None
    results = find(node, rule.path)
    if not results:
        return None
    value = results[0]
    if isinstance(value, str):
        # JSON can spell a lone surrogate, which cannot be encoded into a URL or stored.
        value = value.encode("utf-8", "replace").decode("utf-8")
    elif isinstance(value, int | float):  # bool is an int
        value = json.dumps(value)
    else:
        return None
    if field == "description" and looks_like_html(value):
        return html_to_text(value)
    return value


def _absolute(base_url: str, value: str) -> str | None:
    try:
        return urljoin(base_url, value)
    except ValueError:  # the page gave something that is not a URL, such as "http://["
        return None


def _apply_regex(pattern: str, value: str) -> str | None:
    try:
        match = regex.search(pattern, value, timeout=_REGEX_SECONDS)
    except TimeoutError:
        return None
    if match is None:
        return None
    return match.group(1) if match.re.groups else match.group(0)


def _read_date(value: str, date_format: str | None) -> str | None:
    if date_format is None:
        return iso_date_or_none(value)
    try:
        parsed = datetime.strptime(value, date_format)
    except ValueError:
        return None
    return parsed.isoformat() if "%H" in date_format else parsed.date().isoformat()
