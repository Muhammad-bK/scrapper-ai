"""A collection run: one site from the list pass to the vacancy updates, with no AI (SDD 8.1, 8.5).

No database transaction is open while pages are fetched: every database call below opens and closes
its own short connection, and the list and detail passes run between them.
This module must never import ``src.llm``, directly or through another module (AGENTS.md 6).
"""

from datetime import UTC, datetime, timedelta

from src.budget_run import RunBudget
from src.config import get_settings
from src.engine import ListResult, detail_pass, list_pass
from src.fetch import Fetcher, LiveFetcher
from src.identity import assign_keys, list_fingerprint
from src.matching import title_could_match
from src.models import (
    DetailState,
    Outcome,
    Reason,
    Recipe,
    RecipeOrigin,
    RecipeState,
    RunKind,
    SiteState,
    TaskKind,
)
from src.recipes import get_active_recipe, latest_recipe, recipe_from_row, save_recipe
from src.runs import (
    RunCounts,
    RunDecision,
    decide_outcome,
    finish_run,
    has_complete_run,
    previous_complete_seen,
    start_run,
)
from src.scheduler import schedule_next
from src.sites import active_watches, get_site, is_stopped, record_site_result, set_site_state
from src.tasks import enqueue
from src.vacancies import SeenJob, apply_run_results, known_vacancies

REREAD_AFTER_DAYS = 7  # COL-7
REREAD_PER_RUN = 50

# Only these outcomes may write to `vacancies`. Any other run leaves every vacancy as it was.
_APPLIED_OUTCOMES = (Outcome.RESULTS, Outcome.PARTIAL_COVERAGE, Outcome.SUCCESSFUL_EMPTY)
_RETRY_STATES = (DetailState.INCOMPLETE, DetailState.LISTED_ONLY)
_UNPROVEN_DETAIL = (
    "Jobs were found by a recipe that was approved on an empty page. A sample waits for approval."
)
_SAMPLE_REJECTED = "The sample was rejected. Load a new recipe or start a repair."


def needs_detail(job_key: str, fingerprint: str, known: dict[str, dict]) -> bool:
    """True for a new job, a changed list fingerprint, a stored job without a full detail read, or one
    whose text retention removed (it is back, so its text must be read again)."""
    stored = known.get(job_key)
    if stored is None:
        return True
    return (
        stored["list_fingerprint"] != fingerprint
        or stored["detail_state"] in _RETRY_STATES
        or stored.get("text_removed_at") is not None
    )


def qualifies(title: str, total_seen: int, watches: list[dict], size_limit: int) -> bool:
    """The size rule (DEL-2): up to the limit every job qualifies; above it, a title a watch could match."""
    if total_seen <= size_limit:
        return True
    return any(title_could_match(watch["criteria"], title) for watch in watches)


def due_for_reread(keys: list[str], known: dict[str, dict], now: datetime) -> list[int]:
    """The positions in `keys` of the full jobs last read too long ago, the oldest read first (COL-7)."""
    oldest_allowed = now - timedelta(days=REREAD_AFTER_DAYS)
    due = [
        index
        for index, key in enumerate(keys)
        if key in known
        and known[key]["detail_state"] == DetailState.FULL
        and known[key]["detail_fetched_at"] < oldest_allowed
    ]
    return sorted(due, key=lambda index: known[keys[index]]["detail_fetched_at"])


def collect_site(site_id: int, fetcher: Fetcher | None = None, now: datetime | None = None) -> int:
    """Run one site from start to finish and return the run id. Only a test passes a fetcher.

    Every run, skipped and failed ones too, ends by setting the site's next run time (SDD 11.3). That
    time counts from the finish, or from `now` when the caller gave one.
    """
    given_now = now
    if now is None:
        now = datetime.now(UTC)
    site = get_site(site_id)
    if site is None:
        raise ValueError("site not found")
    try:
        return _collect(site_id, site, fetcher, now)
    finally:
        # Also after an error, so a broken site is not queued again on the next tick.
        schedule_next(site_id, given_now if given_now is not None else datetime.now(UTC))


def _collect(site_id: int, site: dict, fetcher: Fetcher | None, now: datetime) -> int:
    row = get_active_recipe(site_id)
    stopped = is_stopped(site_id)
    if stopped or row is None:
        return _skip(site_id, None if row is None else row["id"], stopped=stopped, has_recipe=row is not None)

    recipe = recipe_from_row(row)
    run_id = start_run(site_id, row["id"], RunKind.COLLECT)
    budget = RunBudget(recipe.limits)
    if fetcher is None:
        fetcher = LiveFetcher(site_id, site["allowed_hosts"], budget)
    elif fetcher.budget is None:
        fetcher.budget = budget  # the run and the fetcher count on the same budget

    listing = list_pass(recipe, fetcher, budget)
    if not row["proven"] and listing.jobs:
        _hold_for_approval(site_id, run_id, row, listing, budget)
        return run_id
    known = known_vacancies(site_id)
    watches = active_watches(site_id)
    seen, details_left = _read_details(recipe, listing, fetcher, budget, known, watches, now)

    decision = decide_outcome(
        stopped=False,
        has_recipe=True,
        listing=listing,
        previous_complete_seen=previous_complete_seen(site_id),
        details_left=details_left,
        has_empty_marker=recipe.listing.empty_marker is not None,
    )
    counts = RunCounts(seen=len(listing.jobs) + listing.dropped)
    if decision.outcome in _APPLIED_OUTCOMES:
        counts = apply_run_results(
            site_id=site_id,
            recipe_version=row["version"],
            company_default=site["name"],
            seen=seen,
            dropped=listing.dropped,
            before_first_complete_run=not has_complete_run(site_id),
            now=now,
            complete=decision.complete,
        )
    counts = counts.model_copy(
        update={
            "site_count": listing.site_count,
            "pages": budget.pages,
            "requests": budget.requests,
            "bytes": budget.bytes,
        }
    )
    _finish(site_id, run_id, decision, counts, listing.error_detail)
    return run_id


def _hold_for_approval(
    site_id: int, run_id: int, row: dict, listing: ListResult, budget: RunBudget
) -> None:
    """An unproven recipe found its first jobs: write no vacancy and ask a user to look (SDD 12.8).

    The same recipe is saved as a new version with a sample queued, unless a sample already waits or
    the last one was rejected.
    """
    decision = RunDecision(
        outcome=Outcome.SKIPPED, reason=Reason.VALIDATION_FAILED, complete=False, completeness=None
    )
    counts = RunCounts(
        seen=len(listing.jobs) + listing.dropped,
        site_count=listing.site_count,
        pages=budget.pages,
        requests=budget.requests,
        bytes=budget.bytes,
    )
    _finish(site_id, run_id, decision, counts, _UNPROVEN_DETAIL)

    latest = latest_recipe(site_id)
    if latest["state"] == RecipeState.REJECTED:
        set_site_state(site_id, get_site(site_id)["state"], _SAMPLE_REJECTED)
    # Superseded: a rollback restored the unproven recipe over a later version.
    elif latest["id"] == row["id"] or latest["state"] == RecipeState.SUPERSEDED:
        copy = save_recipe(site_id, recipe_from_row(row), RecipeOrigin(row["origin"]))
        enqueue(TaskKind.SAMPLE, site_id, {"version": copy["version"]})
        set_site_state(site_id, SiteState.AWAITING_APPROVAL)


def _skip(site_id: int, recipe_id: int | None, *, stopped: bool, has_recipe: bool) -> int:
    """Record a run that fetches nothing: the site is stopped, or it has no active recipe."""
    run_id = start_run(site_id, recipe_id, RunKind.COLLECT)
    decision = decide_outcome(
        stopped=stopped,
        has_recipe=has_recipe,
        listing=None,
        previous_complete_seen=None,
        details_left=0,
    )
    _finish(site_id, run_id, decision, RunCounts())
    return run_id


def _finish(
    site_id: int, run_id: int, decision: RunDecision, counts: RunCounts, detail: str | None = None
) -> None:
    """Store how the run ended, then count it for the site, before `schedule_next` reads the state."""
    finish_run(run_id, decision, counts, detail)
    record_site_result(site_id, run_id, decision.outcome, decision.reason, datetime.now(UTC))


def _read_details(
    recipe: Recipe,
    listing: ListResult,
    fetcher: Fetcher,
    budget: RunBudget,
    known: dict[str, dict],
    watches: list[dict],
    now: datetime,
) -> tuple[list[SeenJob], int]:
    """Run the detail pass for the jobs that need it (SDD 8.5). Returns the seen jobs and `details_left`."""
    jobs = listing.jobs
    if not jobs:
        return [], 0
    keys = assign_keys([job.fields for job in jobs])
    prints = [list_fingerprint(job.fields) for job in jobs]

    # index -> (fields, detail_fetched, detail_ok). A job that is not read keeps its list fields.
    read: dict[int, tuple[dict[str, str], bool, bool]]
    details_left = 0
    if recipe.detail is None:
        read = {index: (dict(job.fields), True, True) for index, job in enumerate(jobs)}
    else:
        read = {index: (dict(job.fields), False, False) for index, job in enumerate(jobs)}
        total_seen = len(jobs) + listing.dropped
        size_limit = get_settings().scraper_size_limit
        picked = [
            index
            for index, job in enumerate(jobs)
            if needs_detail(keys[index][0], prints[index], known)
            and qualifies(job.fields["title"], total_seen, watches, size_limit)
        ]
        picked.sort(key=lambda index: keys[index][0] in known)  # stable: new keys first, then the rest
        # Weekly re-reads come last and are never counted in `details_left`: they wait for the next run.
        stale = due_for_reread([key for key, _ in keys], known, now)
        rereads = [index for index in stale if index not in picked][:REREAD_PER_RUN]
        for position, index in enumerate([*picked, *rereads]):
            if budget.exhausted() is not None:
                details_left += max(len(picked) - position, 0)
                break
            result = detail_pass(recipe, jobs[index], fetcher, budget)
            if result.error_reason is None:
                read[index] = (result.fields, True, True)
            elif result.error_reason == Reason.LIMIT_REACHED:
                details_left += position < len(picked)
            else:
                read[index] = (dict(jobs[index].fields), True, False)

    seen = [
        SeenJob(
            key=key,
            key_strength=strength,
            fields=read[index][0],
            list_fingerprint=prints[index],
            detail_fetched=read[index][1],
            detail_ok=read[index][2],
        )
        for index, (key, strength) in enumerate(keys)
    ]
    return seen, details_left
