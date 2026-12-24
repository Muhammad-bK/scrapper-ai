"""The engine: replays a recipe over a site with no AI and no database (SDD 7).

It receives a fetcher and never opens a connection itself. This module holds the list pass (SDD 7.1)
and the detail pass (SDD 7.2).
"""

from typing import Any, Literal
from urllib.parse import quote

from pydantic import BaseModel

from src.budget_run import RunBudget
from src.extract import extract_value, marker_present, parse_document, read_count, select_items
from src.fetch import Fetcher, FetchError
from src.logsafe import scrub
from src.models import Pagination, Reason, Recipe
from src.structured import fields_from_posting, find_job_postings
from src.textclean import main_text

_DESCRIPTION_CHARS = 50_000


class ListedJob(BaseModel):
    fields: dict[str, str]  # field name -> cleaned value; empty values are left out
    page_url: str


class ListResult(BaseModel):
    jobs: list[ListedJob]
    dropped: int = 0  # items with no title or no URL
    pages: int
    site_count: int | None
    anchors_ok: bool
    empty_marker_seen: bool
    stopped_by: Literal["end", "limit", "error"]
    error_reason: Reason | None = None
    error_status: int | None = None
    error_detail: str | None = None


class DetailResult(BaseModel):
    fields: dict[str, str]
    anchors_ok: bool
    error_reason: Reason | None = None
    error_detail: str | None = None


def page_url_for(start_url: str, pagination: Pagination, page_index: int) -> str:
    """The start URL with `pagination.param` set to `start + page_index * step`.

    An existing value of the parameter is replaced in place. Other parameters keep their order and spelling.
    """
    if pagination.param is None:
        raise ValueError("page_url_for needs pagination.param")
    value = str(pagination.start + page_index * pagination.step)
    base, hash_mark, fragment = start_url.partition("#")
    path, _, query = base.partition("?")

    parts: list[str] = []
    replaced = False
    for part in query.split("&") if query else []:
        if part.split("=", 1)[0] == pagination.param:
            if not replaced:
                parts.append(f"{pagination.param}={value}")
                replaced = True
            continue
        parts.append(part)
    if not replaced:
        parts.append(f"{pagination.param}={value}")
    return f"{path}?{'&'.join(parts)}{hash_mark}{fragment}"


def list_pass(recipe: Recipe, fetcher: Fetcher, budget: RunBudget) -> ListResult:
    """Read every list page the recipe reaches and return the jobs plus the facts about the pass."""
    result = ListResult(
        jobs=[], pages=0, site_count=None, anchors_ok=True, empty_marker_seen=False, stopped_by="end"
    )
    seen: set[tuple[str, str]] = set()
    visited: set[str] = set()
    for start_index, start_url in enumerate(recipe.start_urls):
        if not _read_start_url(recipe, fetcher, budget, start_url, start_index == 0, result, seen, visited):
            break
    return result


def _read_start_url(
    recipe: Recipe,
    fetcher: Fetcher,
    budget: RunBudget,
    start_url: str,
    first_start: bool,
    result: ListResult,
    seen: set[tuple[str, str]],
    visited: set[str],
) -> bool:
    """Follow one start URL page by page. False when the whole pass must stop."""
    listing = recipe.listing
    fmt = listing.format
    pagination = listing.pagination
    page_index = 0
    url = page_url_for(start_url, pagination, 0) if pagination.kind == "param" else start_url

    while True:
        if budget.exhausted() is not None or not budget.pages_left():
            result.stopped_by = "limit"
            return False
        first_page = first_start and page_index == 0
        visited.add(url)

        try:
            page = fetcher.get(url, accept=fmt)
        except FetchError as exc:
            _stop_with_error(result, exc.reason, exc.detail, exc.status)
            return False
        budget.charge_page()
        result.pages += 1
        page_url = page.url
        visited.add(page_url)

        try:
            doc = parse_document(page.text, fmt)
        except ValueError as exc:
            _stop_with_error(result, Reason.STRUCTURE_CHANGED, str(exc))
            return False

        for marker in listing.anchors:
            if not marker_present(doc, page.text, marker, fmt):
                if first_page:
                    result.anchors_ok = False
                _stop_with_error(result, Reason.STRUCTURE_CHANGED, "anchor missing on a list page")
                return False

        if first_page:
            if listing.count is not None:
                result.site_count = read_count(doc, listing.count, fmt)
            if listing.empty_marker is not None:
                result.empty_marker_seen = marker_present(doc, page.text, listing.empty_marker, fmt)

        items = select_items(doc, listing.item, fmt)
        new_jobs = _add_jobs(recipe, items, page_url, result, seen)

        if pagination.kind == "none":
            return True
        if pagination.kind == "next_link":
            next_url = extract_value(doc, pagination.next, fmt, base_url=page_url, field="url")
            if not next_url or next_url in visited:
                return True
            url = next_url
        else:
            if not items or new_jobs == 0:
                return True
            page_index += 1
            url = page_url_for(start_url, pagination, page_index)


def _add_jobs(
    recipe: Recipe, items: list[Any], page_url: str, result: ListResult, seen: set[tuple[str, str]]
) -> int:
    """Read each item's fields and keep the new jobs. Returns how many were added."""
    fmt = recipe.listing.format
    added = 0
    for item in items:
        fields: dict[str, str] = {}
        for rule in recipe.listing.fields:
            value = extract_value(item, rule, fmt, base_url=page_url, field=rule.name)
            if value:
                fields[rule.name] = value
        title, url = fields.get("title"), fields.get("url")
        if not title or not url:
            result.dropped += 1
            continue
        if (url, title) in seen:
            continue  # the same job shown on two pages
        seen.add((url, title))
        result.jobs.append(ListedJob(fields=fields, page_url=page_url))
        added += 1
    return added


def _stop_with_error(result: ListResult, reason: Reason, detail: str, status: int | None = None) -> None:
    result.stopped_by = "error"
    result.error_reason = reason
    result.error_status = status
    result.error_detail = scrub(detail, 300)


def detail_url(recipe: Recipe, job: ListedJob) -> str:
    """The job's own page: `detail.url_template` filled with its URL-encoded `posting_id`, else its `url`.

    A job with no `posting_id` value falls back to its `url`, so no request goes to a half-filled template.
    """
    template = recipe.detail.url_template if recipe.detail is not None else None
    posting_id = job.fields.get("posting_id")
    if template is not None and posting_id:
        return template.replace("{posting_id}", quote(posting_id, safe=""))
    return job.fields["url"]


def detail_pass(recipe: Recipe, job: ListedJob, fetcher: Fetcher, budget: RunBudget) -> DetailResult:
    """Read one job's own page and return the list fields with the detail fields laid on top."""
    detail = recipe.detail
    if detail is None:
        return DetailResult(fields=dict(job.fields), anchors_ok=True)
    limit = budget.exhausted()
    if limit is not None:
        return DetailResult(
            fields=dict(job.fields), anchors_ok=True, error_reason=Reason.LIMIT_REACHED, error_detail=limit
        )

    fmt = detail.format
    try:
        page = fetcher.get(detail_url(recipe, job), accept=fmt)
    except FetchError as exc:
        return _detail_error(job, exc.reason, exc.detail)
    try:
        doc = parse_document(page.text, fmt)
    except ValueError as exc:
        return _detail_error(job, Reason.STRUCTURE_CHANGED, str(exc))
    for marker in detail.anchors:
        if not marker_present(doc, page.text, marker, fmt):
            return _detail_error(job, Reason.STRUCTURE_CHANGED, "anchor missing on a job page")

    found: dict[str, str] = {}
    for rule in detail.fields:
        if rule.main_text:
            value = (main_text(page.text) or "")[:_DESCRIPTION_CHARS]
        else:
            value = extract_value(doc, rule, fmt, base_url=page.url, field=rule.name) or ""
        if value:
            found[rule.name] = value

    if fmt == "html" and detail.structured_data != "off":
        postings = find_job_postings(page.text)
        if postings:
            structured = fields_from_posting(postings[0])
            if detail.structured_data == "prefer":
                found.update(structured)
            else:
                found = {**structured, **found}

    return DetailResult(fields={**job.fields, **found}, anchors_ok=True)


def _detail_error(job: ListedJob, reason: Reason, detail: str) -> DetailResult:
    """The list fields unchanged, with the reason the job page could not be read."""
    return DetailResult(
        fields=dict(job.fields), anchors_ok=False, error_reason=reason, error_detail=scrub(detail, 300)
    )
