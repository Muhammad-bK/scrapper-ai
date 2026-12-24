"""The sample run: try a proposed recipe on a small part of its site (SET-2, SDD 12.9).

A sample reads the first list page and a few job pages, stores what it found on the recipe row for a
person to look at, and keeps the pages it read for replay. It never writes to ``vacancies``.
"""

from src.budget_run import RunBudget
from src.config import get_settings
from src.engine import ListResult, detail_pass, list_pass
from src.fetch import Fetcher, LiveFetcher
from src.models import Limits, RecipeState, RunKind
from src.page_store import RecordingFetcher, save_recorded_pages
from src.recipes import get_recipe, recipe_from_row, store_sample
from src.runs import RunCounts, decide_outcome, finish_run, start_run
from src.sites import get_site

SAMPLE_JOBS = 10
_SAMPLE_DESCRIPTION_CHARS = 500
_SAMPLE_LIMITS = Limits(max_pages=1, max_requests=15, max_megabytes=20, max_seconds=120)


def sample_recipe(site_id: int, version: int, fetcher: Fetcher | None = None) -> dict:
    """Run a proposed recipe on its first list page and up to ``SAMPLE_JOBS`` job pages.

    Stores the sample and the pages read on the recipe, records a ``sample`` run, and returns the sample.
    """
    site = get_site(site_id)
    if site is None:
        raise ValueError("site not found")
    row = get_recipe(site_id, version)
    if row is None:
        raise ValueError("recipe not found")
    if row["state"] != RecipeState.PROPOSED:
        raise ValueError("recipe is not waiting for a decision")
    recipe = recipe_from_row(row).model_copy(update={"limits": _SAMPLE_LIMITS})

    run_id = start_run(site_id, row["id"], RunKind.SAMPLE)
    budget = RunBudget(recipe.limits)
    if fetcher is None:
        fetcher = LiveFetcher(site_id, site["allowed_hosts"], budget)
    elif fetcher.budget is None:
        fetcher.budget = budget
    recording = RecordingFetcher(fetcher)

    listing = list_pass(recipe, recording, budget)
    list_pages = len(recording.pages)
    jobs = [detail_pass(recipe, job, recording, budget).fields for job in listing.jobs[:SAMPLE_JOBS]]

    sample = _build_sample(listing, jobs)
    store_sample(row["id"], sample)
    save_recorded_pages(
        row["id"],
        [
            (url, "list" if index < list_pages else "detail", content_type, body)
            for index, (url, content_type, body) in enumerate(recording.pages)
        ],
    )

    # One list page is read on purpose: the page limit is a normal end, and the total cannot be compared.
    judged = listing
    if listing.stopped_by == "limit" and budget.exhausted() is None:
        judged = listing.model_copy(update={"stopped_by": "end", "site_count": None})
    decision = decide_outcome(
        stopped=False,
        has_recipe=True,
        listing=judged,
        previous_complete_seen=None,
        details_left=0,
        has_empty_marker=recipe.listing.empty_marker is not None,
    )
    finish_run(run_id, decision, RunCounts(pages=budget.pages, requests=budget.requests, bytes=budget.bytes))
    return sample


def _build_sample(listing: ListResult, jobs: list[dict[str, str]]) -> dict:
    """The stored sample: the jobs with short descriptions, and the facts a person needs to judge them."""
    minimum = get_settings().scraper_min_description_chars
    full = sum(len(job.get("description", "")) >= minimum for job in jobs)
    shown = [
        {**job, "description": job["description"][:_SAMPLE_DESCRIPTION_CHARS]}
        if "description" in job
        else job
        for job in jobs
    ]
    return {
        "jobs": shown,
        "summary": {
            "jobs_on_first_page": len(listing.jobs),
            "dropped": listing.dropped,
            "site_count": listing.site_count,
            "anchors_ok": listing.anchors_ok,
            "empty_marker_seen": listing.empty_marker_seen,
            "full_descriptions": full,
            "problems": _problems(listing, len(jobs) - full),
        },
    }


def _problems(listing: ListResult, short_descriptions: int) -> list[str]:
    """One plain sentence for each thing a person should know before approving."""
    problems: list[str] = []
    if not listing.anchors_ok:
        problems.append("An anchor is missing on the list page.")
    elif listing.stopped_by == "error":
        problems.append(
            f"The list page could not be read: {listing.error_reason.value} ({listing.error_detail})."
        )
    elif not listing.jobs and not listing.empty_marker_seen:
        problems.append("No job was found and the empty-page marker is not on the page.")
    if listing.dropped:
        problems.append(f"Items with no title or no URL: {listing.dropped}.")
    if short_descriptions:
        problems.append(f"Sampled jobs with no full description: {short_descriptions}.")
    return problems
