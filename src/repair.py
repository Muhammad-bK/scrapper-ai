"""Repair: set-up started again by the user when a live recipe stopped working (SDD 14; REP-1 to REP-3).

Plain analysis is tried first, which is free, then the AI. The AI also gets the old recipe and what went
wrong. A repaired recipe must pass the checks of SDD 12.5 and the continuity check, so the jobs the site
already has keep their keys. The old recipe stays `active`, and the site keeps its state, until the user
approves the new sample.

`run_repair` takes no lock of its own: the caller holds the site's lock (the worker, or the `repair`
command), as for `run_setup`.
"""

from collections.abc import Callable
from decimal import Decimal

from src.ai_setup import run_ai_loop
from src.assess import assess_page
from src.budget import create_attempt
from src.budget_run import RunBudget
from src.db import connection
from src.fetch import Fetcher, FetchError
from src.identity import assign_keys
from src.llm import generate_structured
from src.logsafe import scrub
from src.models import (
    AttemptKind,
    AttemptState,
    Recipe,
    RecipeOrigin,
    RunKind,
    SiteState,
    TaskKind,
    VacancyStatus,
)
from src.plain_setup import run_plain_setup
from src.recipes import get_active_recipe
from src.setup_flow import _fetcher_for, _finish_attempt, _get_attempt, _report, _setup_limits, propose
from src.sites import _check_owner_id, get_site
from src.tasks import enqueue
from src.vacancies import known_vacancies
from src.validate import Check, ValidationReport, validate_recipe

EVIDENCE_MAX_CHARS = 500
CONTINUITY_MIN = 5  # known open vacancies and jobs read, below which the check is skipped (SDD 14)
NO_COLLECTION = "No collection has finished for this site yet."

# A site with a live recipe: a working one, or one whose collections keep failing.
REPAIRABLE_STATES = (SiteState.ACTIVE, SiteState.NEEDS_ATTENTION)


def failure_evidence(site_id: int) -> str:
    """What went wrong in the site's latest collection: outcome, reason code and scrubbed detail.

    At most 500 characters, and never page content: the run's detail is written by the engine.
    """
    with connection() as conn:
        run = conn.execute(
            "SELECT outcome, reason, detail FROM runs"
            " WHERE site_id = %s AND kind = %s AND finished_at IS NOT NULL"
            " ORDER BY finished_at DESC, id DESC LIMIT 1",
            (site_id, RunKind.COLLECT),
        ).fetchone()
    if run is None:
        return NO_COLLECTION
    text = f"The latest collection ended with outcome {run['outcome']}, reason {run['reason']}."
    if run["detail"]:
        text += f" Detail: {scrub(run['detail'])}"
    return text[:EVIDENCE_MAX_CHARS]


def continuity_check(jobs: list[dict[str, str]], known: dict[str, dict]) -> Check:
    """Do the jobs the new recipe read keep the keys the site's vacancies already have? (REP-2)"""
    known_open = sum(1 for row in known.values() if row["status"] == VacancyStatus.OPEN)
    if known_open < CONTINUITY_MIN or len(jobs) < CONTINUITY_MIN:
        return Check(name="continuity", passed=True, detail="skipped: too few jobs to compare")
    keys = [key for key, _strength in assign_keys(jobs)]
    matched = sum(1 for key in keys if key in known)
    return Check(
        name="continuity",
        passed=matched * 2 >= len(keys),
        detail=(
            f"{matched} of {len(keys)} jobs read have the key of a vacancy the site already has "
            "(at least half needed). Keep reading the job id from the same place as the old recipe."
        ),
    )


def _with_continuity(report: ValidationReport, known: dict[str, dict]) -> ValidationReport:
    """The report with the continuity check added. A failed continuity check fails the report."""
    check = continuity_check(report.sample, known)
    passed = report.passed and check.passed
    return report.model_copy(
        update={"checks": [*report.checks, check], "passed": passed, "unproven": report.unproven and passed}
    )


def start_repair(site_id: int, owner_id: str, max_cost_usd: Decimal, hint: str | None) -> tuple[int, int]:
    """Open a repair attempt under the user's maximum cost and queue its task (REP-1).

    Return the attempt id and the task id. The site's state is not changed: the old recipe goes on
    collecting.
    """
    _check_owner_id(owner_id)
    site = get_site(site_id)
    if site is None:
        raise ValueError("site not found")
    if site["state"] not in REPAIRABLE_STATES or get_active_recipe(site_id) is None:
        raise ValueError("repair needs a site with a live recipe")

    attempt_id = create_attempt(site_id, AttemptKind.REPAIR, max_cost_usd, owner_id, hint)
    task_id = enqueue(TaskKind.REPAIR, site_id, {"attempt_id": attempt_id})
    if task_id is None:
        _finish_attempt(attempt_id, AttemptState.FAILED, {"stopped_because": "already_running"})
        raise ValueError("a repair is already running for this site")
    return attempt_id, task_id


def run_repair(attempt_id: int, fetcher: Fetcher | None = None, generate: Callable | None = None) -> dict:
    """The `repair` task: plain analysis, then the AI, and propose the recipe that passes every check.

    An unexpected error still leaves the attempt `failed`; the error then goes on to the caller. The
    site and its active recipe are never changed here.
    """
    attempt = _get_attempt(attempt_id)
    if attempt is None:
        raise ValueError("attempt not found")
    if attempt["kind"] != AttemptKind.REPAIR or attempt["state"] != AttemptState.RUNNING:
        raise ValueError("this attempt is not a running repair")
    site = get_site(attempt["site_id"])
    if site is None:
        raise ValueError("site not found")

    finished = False
    try:
        result = _run_repair(attempt, site, fetcher, generate or generate_structured)
        finished = True
        return result
    finally:
        if not finished:
            _finish_attempt(attempt_id, AttemptState.FAILED, _report(attempt_id, "error"))


def _run_repair(attempt: dict, site: dict, fetcher: Fetcher | None, generate: Callable) -> dict:
    attempt_id = attempt["id"]
    site_id = site["id"]
    active = get_active_recipe(site_id)
    if active is None:
        raise ValueError("repair needs a site with a live recipe")
    budget = RunBudget(_setup_limits())
    fetcher = _fetcher_for(site, fetcher, budget)

    try:
        page = fetcher.get(site["url"])
    except FetchError as error:
        report = _report(attempt_id, "fetch_failed")
        report["reason"] = error.reason.value
        _finish_attempt(attempt_id, AttemptState.FAILED, report)
        return _result(attempt_id, AttemptState.FAILED)

    known = known_vacancies(site_id)

    # Free step first: plain analysis, kept only when it also keeps the keys.
    assessment = assess_page(site["url"], page, None, site["allowed_hosts"])
    found = run_plain_setup(site, assessment, page, fetcher)
    if found is not None:
        recipe, plain_report, pages = found
        checked_report = _with_continuity(plain_report, known)
        if checked_report.passed:
            return _propose(attempt_id, site_id, recipe, RecipeOrigin.PLAIN, checked_report, pages,
                            _report(attempt_id, "plain_recipe_found"))

    def checked(recipe: Recipe, site: dict, fetcher: Fetcher) -> ValidationReport:
        return _with_continuity(validate_recipe(recipe, site, fetcher), known)

    result = run_ai_loop(
        attempt_id=attempt_id,
        site=site,
        fetcher=fetcher,
        first_pages=[page],
        hint=attempt["hint"],
        old_recipe=active["body"],
        failure=failure_evidence(site_id),
        generate=generate,
        validate=checked,
    )
    report = _report(attempt_id, result.stopped_because, result)
    if result.recipe is not None and result.report is not None:
        return _propose(attempt_id, site_id, result.recipe, RecipeOrigin.AI, result.report, result.pages,
                        report)
    _finish_attempt(attempt_id, AttemptState.STOPPED_AT_CAP, report)
    return _result(attempt_id, AttemptState.STOPPED_AT_CAP)


def _propose(attempt_id: int, site_id: int, recipe: Recipe, origin: RecipeOrigin, report: ValidationReport,
             pages: list[tuple[str, str, str]], attempt_report: dict) -> dict:
    """Save the new version as proposed. The site is active or needs attention, so it keeps its state."""
    row = propose(site_id, recipe, origin, report, pages)
    _finish_attempt(attempt_id, AttemptState.SUCCEEDED, attempt_report, row["id"])
    return _result(attempt_id, AttemptState.SUCCEEDED, row["version"], origin)


def _result(attempt_id: int, state: AttemptState, version: int | None = None,
            origin: RecipeOrigin | None = None) -> dict:
    return {
        "attempt_id": attempt_id,
        "state": state.value,
        "recipe_version": version,
        "method": None if origin is None else origin.value,
    }
