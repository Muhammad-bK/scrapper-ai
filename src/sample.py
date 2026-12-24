"""The sample run: try a proposed recipe on a small part of its site (SET-2, SDD 12.9).

A sample runs the recipe checks (SDD 12.5), stores what they found and their report on the recipe row
for a person to look at, and keeps the pages they read for replay. It never writes to ``vacancies``.
"""

from src.budget_run import RunBudget
from src.fetch import Fetcher, LiveFetcher
from src.models import Completeness, Outcome, Reason, RecipeState, RunKind
from src.page_store import RecordingFetcher, save_recorded_pages
from src.recipes import get_recipe, recipe_from_row, store_sample
from src.runs import RunCounts, RunDecision, finish_run, start_run
from src.sites import get_site
from src.validate import CHECK_LIMITS, ValidationReport, validate_recipe


def sample_recipe(site_id: int, version: int, fetcher: Fetcher | None = None) -> dict:
    """Run the recipe checks on a proposed recipe and store their sample, report and pages.

    Records a ``sample`` run and returns the sample.
    """
    site = get_site(site_id)
    if site is None:
        raise ValueError("site not found")
    row = get_recipe(site_id, version)
    if row is None:
        raise ValueError("recipe not found")
    if row["state"] != RecipeState.PROPOSED:
        raise ValueError("recipe is not waiting for a decision")
    recipe = recipe_from_row(row)

    run_id = start_run(site_id, row["id"], RunKind.SAMPLE)
    budget = RunBudget(CHECK_LIMITS)
    if fetcher is None:
        fetcher = LiveFetcher(site_id, site["allowed_hosts"], budget)
    elif fetcher.budget is None:
        fetcher.budget = budget
    recording = RecordingFetcher(fetcher)

    report = validate_recipe(recipe, site, recording)
    sample = store_validated(row, report, recording.pages)

    counts = RunCounts(pages=report.list_pages, requests=budget.requests, bytes=budget.bytes)
    finish_run(run_id, _decision(report), counts)
    return sample


def store_validated(recipe_row: dict, report: ValidationReport, pages: list[tuple[str, str, str]]) -> dict:
    """The one place that writes a sample: the sample, the check report and the pages the checks read.

    ``pages`` are (url, content_type, body) in the order they were read. The checks read list pages
    first, so the first ``report.list_pages`` of them are list pages and the rest are job pages.
    """
    anchors = next(check for check in report.checks if check.name == "anchors")
    sample = {
        "jobs": report.sample,
        "summary": {
            "jobs_on_first_page": report.jobs_on_first_page,
            "site_count": report.site_count,
            "dropped": report.dropped,
            "full_descriptions": report.full_descriptions,
            "anchors_ok": anchors.passed,
            "empty_marker_seen": report.unproven,
            "problems": [check.detail for check in report.checks if not check.passed],
        },
    }
    store_sample(recipe_row["id"], sample, report.model_dump(mode="json"))
    save_recorded_pages(
        recipe_row["id"],
        [
            (url, "list" if index < report.list_pages else "detail", content_type, body)
            for index, (url, content_type, body) in enumerate(pages)
        ],
    )
    return sample


def _decision(report: ValidationReport) -> RunDecision:
    """How a sample run ended: the checks decide, not the collection outcome table."""
    if not report.passed:
        return RunDecision(
            outcome=Outcome.TOTAL_FAILURE, reason=Reason.VALIDATION_FAILED, complete=False, completeness=None
        )
    if report.unproven:
        completeness = Completeness.VERIFIED if report.site_count == 0 else Completeness.UNVERIFIED
        return RunDecision(
            outcome=Outcome.SUCCESSFUL_EMPTY, reason=Reason.NONE, complete=True, completeness=completeness
        )
    # The checks read only a part of the site, so the count is never compared.
    return RunDecision(
        outcome=Outcome.RESULTS, reason=Reason.NONE, complete=True, completeness=Completeness.UNVERIFIED
    )
