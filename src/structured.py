"""Reads the `JobPosting` data a page carries in JSON-LD blocks (SDD 7.4).

The block is untrusted data: it is only read, never run, and values are copied without interpreting
them. A value of the wrong shape is left out; bad data never fails the page.
"""

import json
from typing import Any

from src.extract import iso_date_or_none, parse_document
from src.textclean import clean_text, html_to_text, looks_like_html

_BLOCK_CHARS = 500_000
_DESCRIPTION_CHARS = 50_000
_FIELD_CHARS = 1_000


def find_job_postings(page_html: str) -> list[dict]:
    """Every `JobPosting` object at the top level, in a top-level list or in a top-level `@graph`."""
    try:
        root = parse_document(page_html, "html")
    except ValueError:
        return []

    postings: list[dict] = []
    for script in root.iter("script"):
        text = script.text or ""
        if script.get("type", "").strip().lower() != "application/ld+json" or len(text) > _BLOCK_CHARS:
            continue
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):  # not JSON, a number too long to read, or nested too deeply
            continue
        candidates = data if isinstance(data, list) else [data]
        if isinstance(data, dict) and isinstance(data.get("@graph"), list):
            candidates = [data, *data["@graph"]]
        postings.extend(item for item in candidates if _is_job_posting(item))
    return postings


def fields_from_posting(posting: dict) -> dict[str, str]:
    """Vacancy fields copied from one posting. A missing or empty value is left out."""
    organization = posting.get("hiringOrganization")
    if isinstance(organization, dict):
        organization = organization.get("name")
    identifier = posting.get("identifier")
    if isinstance(identifier, dict):
        identifier = identifier.get("value")
    if isinstance(identifier, int | float) and not isinstance(identifier, bool):
        identifier = json.dumps(identifier)
    employment = posting.get("employmentType")
    if isinstance(employment, list):
        employment = ", ".join(item for item in employment if isinstance(item, str) and item.strip())

    values = {
        "title": _text(posting.get("title")),
        "description": _description(posting.get("description")),
        "posted_at": _date(posting.get("datePosted")),
        "closes_at": _date(posting.get("validThrough")),
        "employment_type": _text(employment),
        "company": _text(organization),
        "location": _location(posting.get("jobLocation")),
        "posting_id": _text(identifier),
        "work_arrangement": _text(posting.get("jobLocationType")),
    }
    return {field: value for field, value in values.items() if value}


def _is_job_posting(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    kind = item.get("@type")
    return kind == "JobPosting" or (isinstance(kind, list) and "JobPosting" in kind)


def _string(value: Any) -> str:
    """The value when it is a string, else "". JSON can spell a lone surrogate, which cannot be stored."""
    return value.encode("utf-8", "replace").decode("utf-8") if isinstance(value, str) else ""


def _text(value: Any, max_chars: int = _FIELD_CHARS) -> str:
    return clean_text(_string(value), max_chars)


def _description(value: Any) -> str:
    text = _string(value)
    # Searching only up to the last ">" gives the same answer and keeps a run of unclosed "<a" cheap.
    if looks_like_html(text[: text.rfind(">") + 1]):
        text = html_to_text(text)
    return clean_text(text, _DESCRIPTION_CHARS)


def _date(value: Any) -> str | None:
    return iso_date_or_none(_string(value).strip())


def _location(value: Any) -> str:
    places = []
    for place in value if isinstance(value, list) else [value]:
        address = place.get("address") if isinstance(place, dict) else None
        if isinstance(address, dict):
            country = address.get("addressCountry")
            if isinstance(country, dict):
                country = country.get("name")
            parts = (address.get("addressLocality"), address.get("addressRegion"), country)
            address = ", ".join(filter(None, map(_text, parts)))
        if text := _text(address):
            places.append(text)
    return clean_text(" | ".join(places), _FIELD_CHARS)
