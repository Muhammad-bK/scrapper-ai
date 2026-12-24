"""Recipe checks: plain code decides whether a recipe really works on its site (SDD 12.5).

Every recipe from plain analysis or from the AI passes these checks before a user sees it. Each
`detail` sentence is written here. It never carries text from a page, only reason codes and numbers.
"""

from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel

from src.budget_run import RunBudget
from src.config import get_settings
from src.engine import ListedJob, ListResult, detail_pass, detail_url, list_pass
from src.extract import parse_document
from src.fetch import Fetcher, FetchError, FetchResult
from src.models import Limits, Reason, Recipe, recipe_hosts
from src.netguard import host_allowed

CHECK_LIMITS = Limits(max_pages=2, max_requests=8, max_megabytes=20, max_seconds=120)
DETAIL_SAMPLE = 5
SAMPLE_SIZE = 10
SAMPLE_DESCRIPTION_CHARS = 500
MAX_TITLE_CHARS = 200
FAILED_TEXT_CHARS = 1500
CHECK_NAMES = (
    "hosts", "list_page", "anchors", "items", "list_fields", "titles", "count", "pagination", "details",
)


class Check(BaseModel):
    name: str
    passed: bool
    detail: str  # one plain sentence


class ValidationReport(BaseModel):
    passed: bool
    unproven: bool
    checks: list[Check]
    sample: list[dict[str, str]]  # up to 10 jobs, descriptions cut at 500 characters
    jobs_on_first_page: int
    site_count: int | None
    dropped: int  # items with no title or no URL
    full_descriptions: int  # sampled jobs whose description is long enough
    list_pages: int  # list pages that were read


class _FirstRequest:
    """Passes every request on to the real fetcher and remembers how the first one went."""

    def __init__(self, fetcher: Fetcher):
        self._fetcher = fetcher
        self.asked = False
        self.result: FetchResult | None = None
        self.error: FetchError | None = None

    @property
    def budget(self) -> RunBudget | None:
        return self._fetcher.budget

    @budget.setter
    def budget(self, value: RunBudget | None) -> None:
        self._fetcher.budget = value

    def get(self, url: str, accept: Literal["html", "json"] = "html") -> FetchResult:
        first = not self.asked
        self.asked = True
        try:
            result = self._fetcher.get(url, accept=accept)
        except FetchError as exc:
            if first:
                self.error = exc
            raise
        if first:
            self.result = result
        return result


def validate_recipe(recipe: Recipe, site: dict, fetcher: Fetcher) -> ValidationReport:
    """Read at most 2 list pages and 5 job pages with the recipe and judge what came back."""
    allowed: list[str] = list(site["allowed_hosts"])
    foreign_recipe_hosts = sorted(host for host in recipe_hosts(recipe) if not host_allowed(host, allowed))
    if foreign_recipe_hosts:
        return _report_without_requests(len(foreign_recipe_hosts))

    trial = recipe.model_copy(update={"limits": CHECK_LIMITS})
    budget = RunBudget(CHECK_LIMITS)
    watched = _FirstRequest(fetcher)
    listing = list_pass(trial, watched, budget)

    sampled: list[dict[str, str]] = []
    for job in listing.jobs[:DETAIL_SAMPLE]:
        if _on_allowed_host(detail_url(trial, job), allowed):
            sampled.append(detail_pass(trial, job, fetcher, budget).fields)
        else:
            sampled.append(dict(job.fields))  # no request to a host the site does not allow

    min_chars = get_settings().scraper_min_description_chars
    full = sum(1 for fields in sampled if len(fields.get("description", "")) >= min_chars)
    first_page = _jobs_on_first_page(listing.jobs)

    list_check = _list_page_check(watched, listing, trial.listing.format)
    page_read = list_check.passed
    checks = [
        _hosts_check(0, listing.jobs, allowed),
        list_check,
        _anchors_check(listing, page_read),
        _items_check(listing, page_read, trial.listing.empty_marker is not None),
    ]
    if listing.jobs:
        checks += [
            _list_fields_check(listing),
            _titles_check(listing.jobs),
            _count_check(listing, first_page, trial.listing.count is not None),
            _pagination_check(listing, first_page),
            _details_check(full, len(sampled), min_chars),
        ]
    else:
        why = "the first list page could not be read" if not page_read else "no job was found"
        checks += [_skipped(name, why) for name in CHECK_NAMES[4:]]

    sample = sampled + [dict(job.fields) for job in listing.jobs[DETAIL_SAMPLE:SAMPLE_SIZE]]
    for fields in sample:
        if "description" in fields:
            fields["description"] = fields["description"][:SAMPLE_DESCRIPTION_CHARS]

    passed = all(check.passed for check in checks)
    unproven = passed and not listing.jobs and page_read and listing.anchors_ok and listing.empty_marker_seen
    return ValidationReport(
        passed=passed,
        unproven=unproven,
        checks=checks,
        sample=sample,
        jobs_on_first_page=first_page,
        site_count=listing.site_count,
        dropped=listing.dropped,
        full_descriptions=full,
        list_pages=listing.pages,
    )


def failed_checks_text(report: ValidationReport) -> str:
    """One line per failed check, `- <name>: <detail>`, at most 1,500 characters.

    The AI loop puts this text into its next prompt.
    """
    lines = [f"- {check.name}: {check.detail}" for check in report.checks if not check.passed]
    return "\n".join(lines)[:FAILED_TEXT_CHARS]


def _report_without_requests(foreign: int) -> ValidationReport:
    """A recipe that points at a host the site does not allow is judged without a single request."""
    why = "the recipe points at a host that is not allowed, so no page was requested"
    checks = [_hosts_check(foreign, [], [])]
    checks += [_skipped(name, why) for name in CHECK_NAMES[1:]]
    return ValidationReport(
        passed=False,
        unproven=False,
        checks=checks,
        sample=[],
        jobs_on_first_page=0,
        site_count=None,
        dropped=0,
        full_descriptions=0,
        list_pages=0,
    )


def _on_allowed_host(url: str, allowed: list[str]) -> bool:
    host = urlsplit(url).hostname
    return host is not None and host_allowed(host, allowed)


def _jobs_on_first_page(jobs: list[ListedJob]) -> int:
    """The jobs read from the first page that was fetched. Not the start URL: `param` pages change it."""
    if not jobs:
        return 0
    return sum(1 for job in jobs if job.page_url == jobs[0].page_url)


def _skipped(name: str, why: str) -> Check:
    return Check(name=name, passed=True, detail=f"skipped: {why}")


def _hosts_check(foreign_recipe_hosts: int, jobs: list[ListedJob], allowed: list[str]) -> Check:
    foreign_jobs = sum(1 for job in jobs if not _on_allowed_host(job.fields["url"], allowed))
    if foreign_recipe_hosts:
        return Check(
            name="hosts",
            passed=False,
            detail=f"{foreign_recipe_hosts} host(s) in the recipe's addresses are not allowed for this site.",
        )
    if foreign_jobs:
        return Check(
            name="hosts",
            passed=False,
            detail=f"{foreign_jobs} of {len(jobs)} job URLs are on a host that is not allowed for this site.",
        )
    return Check(name="hosts", passed=True, detail="Every start URL and every job URL is on an allowed host.")


def _list_page_check(watched: _FirstRequest, listing: ListResult, fmt: Literal["html", "json"]) -> Check:
    if watched.error is not None:
        status = f", status {watched.error.status}" if watched.error.status is not None else ""
        return Check(
            name="list_page",
            passed=False,
            detail=f"The first list page could not be read (reason {watched.error.reason.value}{status}).",
        )
    if watched.result is None:
        reason = listing.error_reason or Reason.LIMIT_REACHED
        return Check(
            name="list_page",
            passed=False,
            detail=f"The first list page was never requested (reason {reason.value}).",
        )
    try:
        parse_document(watched.result.text, fmt)
    except ValueError:
        return Check(
            name="list_page",
            passed=False,
            detail=f"The first list page could not be read as {fmt} (reason {Reason.STRUCTURE_CHANGED}).",
        )
    return Check(name="list_page", passed=True, detail="The first list page was read.")


def _anchors_check(listing: ListResult, page_read: bool) -> Check:
    if not page_read:
        return _skipped("anchors", "the first list page could not be read")
    if listing.anchors_ok:
        return Check(name="anchors", passed=True, detail="Every anchor is on the first list page.")
    return Check(name="anchors", passed=False, detail="An anchor is missing on the first list page.")


def _items_check(listing: ListResult, page_read: bool, has_empty_marker: bool) -> Check:
    if not page_read:
        return _skipped("items", "the first list page could not be read")
    if listing.jobs:
        return Check(name="items", passed=True, detail=f"{len(listing.jobs)} job(s) were found.")
    if listing.empty_marker_seen:
        detail = "No job was found, and the empty marker is on the first list page."
        return Check(name="items", passed=True, detail=detail)
    if has_empty_marker:
        detail = "No job was found, and the empty marker is not on the first list page."
    else:
        detail = "No job was found, and the recipe has no empty marker."
    return Check(name="items", passed=False, detail=detail)


def _list_fields_check(listing: ListResult) -> Check:
    jobs = len(listing.jobs)
    total = jobs + listing.dropped
    distinct = len({job.fields["url"] for job in listing.jobs})
    dropped_ok = listing.dropped * 10 <= total
    urls_ok = distinct * 10 >= jobs * 9
    detail = (
        f"{listing.dropped} of {total} items have no title or no URL (at most 10% allowed), "
        f"and {distinct} of {jobs} job URLs differ (at least 90% needed)."
    )
    return Check(name="list_fields", passed=dropped_ok and urls_ok, detail=detail)


def _titles_check(jobs: list[ListedJob]) -> Check:
    titles = [job.fields["title"] for job in jobs]
    too_long = sum(1 for title in titles if len(title) > MAX_TITLE_CHARS)
    if too_long:
        return Check(
            name="titles",
            passed=False,
            detail=f"{too_long} of {len(titles)} titles are longer than {MAX_TITLE_CHARS} characters.",
        )
    if len(titles) >= 3 and len(set(titles)) < 2:
        return Check(name="titles", passed=False, detail=f"All {len(titles)} titles are the same.")
    return Check(name="titles", passed=True, detail="Every title is short enough, and the titles differ.")


def _count_check(listing: ListResult, first_page: int, has_count: bool) -> Check:
    if not has_count:
        return Check(name="count", passed=True, detail="The recipe reads no job count.")
    if listing.site_count is None:
        return Check(name="count", passed=False, detail="The job count could not be read as a number.")
    if listing.site_count < first_page:
        return Check(
            name="count",
            passed=False,
            detail=f"The job count reads {listing.site_count}, below the {first_page} jobs on page one.",
        )
    return Check(
        name="count",
        passed=True,
        detail=f"The job count reads {listing.site_count}, at least the {first_page} jobs on the first page.",
    )


def _pagination_check(listing: ListResult, first_page: int) -> Check:
    count = listing.site_count
    if count is None:
        detail = "The job count is unknown, so no second page is needed."
        return Check(name="pagination", passed=True, detail=detail)
    if count <= first_page:
        detail = f"All {count} counted jobs fit on the first page."
        return Check(name="pagination", passed=True, detail=detail)
    later = len(listing.jobs) - first_page
    if listing.pages >= 2 and later > 0:
        return Check(name="pagination", passed=True, detail=f"A second list page brought {later} new job(s).")
    return Check(
        name="pagination",
        passed=False,
        detail=(
            f"The site counts {count} jobs but the first page has {first_page}, "
            "and no second page brought a new job."
        ),
    )


def _details_check(full: int, sampled: int, min_chars: int) -> Check:
    detail = (
        f"{full} of {sampled} sampled jobs have a description of at least {min_chars} characters "
        "(80% needed)."
    )
    return Check(name="details", passed=full * 5 >= sampled * 4, detail=detail)
