"""The set-up ladder: assess, try plain analysis, and use the AI only after the user agreed to a cost.

(SDD 12, 11.2; SET-3, SET-4, SET-9, REG-3, REG-4.)

The two task functions, `run_assessment` and `run_setup`, take no lock of their own: the caller holds
the site's lock (the worker, or the `assess` and `setup` commands). A second session asking for the
same advisory lock would only find it taken.
"""

from collections.abc import Callable
from decimal import Decimal

from psycopg.types.json import Jsonb

from src.ai_setup import LoopResult, run_ai_loop
from src.assess import assess_site
from src.budget import attempt_spent, create_attempt
from src.budget_run import RunBudget
from src.config import get_settings
from src.db import connection
from src.fetch import Fetcher, FetchError, FetchResult, LiveFetcher
from src.llm import generate_structured
from src.models import AttemptKind, AttemptState, Limits, Recipe, RecipeOrigin, SiteState, TaskKind
from src.plain_setup import run_plain_setup
from src.recipes import get_recipe, save_recipe
from src.sample import store_validated
from src.sites import _check_owner_id, get_site, set_site_state
from src.tasks import enqueue
from src.validate import ValidationReport

ASSESS_LIMITS = Limits(max_pages=3, max_requests=20, max_megabytes=30, max_seconds=180)

NO_PLAIN_RECIPE = "No recipe could be built without AI. AI set-up can be started."
AI_STOPPED = "AI set-up stopped without a recipe. See the attempt report."
AI_FAILED = "AI set-up ended with an error. See the attempt report."

# States a site may be assessed in: a new site, or one registered again after it was unsupported (12.2).
_ASSESSABLE = (SiteState.REGISTERED, SiteState.UNSUPPORTED)


def _setup_limits() -> Limits:
    # 80 requests cover the worst case: 2 first pages, robots.txt, 15 pages the AI asks for, and 8
    # submissions that each read up to 7 pages.
    return Limits(max_pages=20, max_requests=80, max_megabytes=100, max_seconds=get_settings().ai_max_seconds)


def _fetcher_for(site: dict, fetcher: Fetcher | None, budget: RunBudget) -> Fetcher:
    """The live fetcher on this budget, or the given one, which gets the budget when it has none."""
    if fetcher is None:
        return LiveFetcher(site["id"], site["allowed_hosts"], budget)
    if fetcher.budget is None:
        fetcher.budget = budget
    return fetcher


def propose(site_id: int, recipe: Recipe, origin: RecipeOrigin, report: ValidationReport,
            pages: list[tuple[str, str, str]]) -> dict:
    """Save a recipe that passed its checks as the next proposed version, with its sample and pages.

    `pages` are the pages the passing checks read, and nothing else: the first `report.list_pages` of
    them are stored as list pages. The site becomes `awaiting_approval` through `save_recipe`.
    """
    row = save_recipe(site_id, recipe, origin)
    store_validated(row, report, pages)
    stored = get_recipe(site_id, row["version"])
    if stored is None:
        raise ValueError("recipe not found")
    return stored


def run_assessment(site_id: int, fetcher: Fetcher | None = None) -> dict:
    """The `assess` task: assess the site with no AI, then try plain analysis (SDD 12.2, 12.3)."""
    site = get_site(site_id)
    if site is None:
        raise ValueError("site not found")
    if site["state"] not in _ASSESSABLE:
        raise ValueError("assessment cannot run in this state")
    budget = RunBudget(ASSESS_LIMITS)
    fetcher = _fetcher_for(site, fetcher, budget)

    assessment, page = assess_site(site_id, fetcher)
    if not assessment.supported:
        return {"supported": False, "reason": assessment.reason}
    if site["state"] == SiteState.UNSUPPORTED:
        # Supported this time: the site starts the ladder again as a registered one.
        set_site_state(site_id, SiteState.REGISTERED)

    found = run_plain_setup(site, assessment, page, fetcher)
    if found is None:
        set_site_state(site_id, SiteState.REGISTERED, NO_PLAIN_RECIPE)
        return {"supported": True, "recipe_version": None, "method": None}
    recipe, report, pages = found
    row = propose(site_id, recipe, RecipeOrigin.PLAIN, report, pages)
    return {"supported": True, "recipe_version": row["version"], "method": "plain"}


def start_setup(site_id: int, owner_id: str, max_cost_usd: Decimal, hint: str | None) -> tuple[int, int]:
    """Open an AI set-up attempt under the user's maximum cost and queue its task (SET-3).

    Return the attempt id and the task id.
    """
    _check_owner_id(owner_id)
    site = get_site(site_id)
    if site is None:
        raise ValueError("site not found")
    if site["state"] != SiteState.REGISTERED:
        # A site with a live recipe that keeps failing is repaired, not set up again.
        raise ValueError("set-up cannot start in this state")
    assessment = site["assessment"]
    if not assessment or assessment.get("supported") is not True:
        raise ValueError("the site was not assessed as supported")

    attempt_id = create_attempt(site_id, AttemptKind.SETUP, max_cost_usd, owner_id, hint)
    task_id = enqueue(TaskKind.SETUP, site_id, {"attempt_id": attempt_id})
    if task_id is None:
        _finish_attempt(attempt_id, AttemptState.FAILED, {"stopped_because": "already_running"})
        raise ValueError("a set-up is already running for this site")
    set_site_state(site_id, SiteState.SETTING_UP)
    return attempt_id, task_id


def run_setup(attempt_id: int, fetcher: Fetcher | None = None, generate: Callable | None = None) -> dict:
    """The `setup` task: run the AI loop for one attempt and propose the recipe it finds (SDD 12.4).

    An unexpected error still leaves the attempt `failed` and the site out of `setting_up`; the error
    then goes on to the caller.
    """
    attempt = _get_attempt(attempt_id)
    if attempt is None:
        raise ValueError("attempt not found")
    if attempt["kind"] != AttemptKind.SETUP or attempt["state"] != AttemptState.RUNNING:
        raise ValueError("this attempt is not a running set-up")
    site = get_site(attempt["site_id"])
    if site is None:
        raise ValueError("site not found")

    finished = False
    try:
        result = _run_setup(attempt, site, fetcher, generate or generate_structured)
        finished = True
        return result
    finally:
        if not finished:
            _finish_attempt(attempt_id, AttemptState.FAILED, _report(attempt_id, "error"))
            _leave_setting_up(site["id"], AI_FAILED)


def _run_setup(attempt: dict, site: dict, fetcher: Fetcher | None, generate: Callable) -> dict:
    attempt_id = attempt["id"]
    site_id = site["id"]
    budget = RunBudget(_setup_limits())
    fetcher = _fetcher_for(site, fetcher, budget)

    try:
        first_pages: list[FetchResult] = [fetcher.get(site["url"])]
    except FetchError as error:
        report = _report(attempt_id, "fetch_failed")
        report["reason"] = error.reason.value
        _finish_attempt(attempt_id, AttemptState.FAILED, report)
        _leave_setting_up(site_id, f"AI set-up could not read the site's page ({error.reason.value}).")
        return {"attempt_id": attempt_id, "state": AttemptState.FAILED.value, "recipe_version": None}
    sample_job_url = (site["assessment"] or {}).get("sample_job_url")
    if sample_job_url:
        try:
            first_pages.append(fetcher.get(sample_job_url))
        except FetchError:
            pass  # the first call can do without the job page; the AI may ask for another one

    result = run_ai_loop(
        attempt_id=attempt_id,
        site=site,
        fetcher=fetcher,
        first_pages=first_pages,
        hint=attempt["hint"],
        generate=generate,
    )
    report = _report(attempt_id, result.stopped_because, result)
    if result.recipe is not None and result.report is not None:
        row = propose(site_id, result.recipe, RecipeOrigin.AI, result.report, result.pages)
        _finish_attempt(attempt_id, AttemptState.SUCCEEDED, report, row["id"])
        return {
            "attempt_id": attempt_id, "state": AttemptState.SUCCEEDED.value, "recipe_version": row["version"],
        }
    _finish_attempt(attempt_id, AttemptState.STOPPED_AT_CAP, report)
    _leave_setting_up(site_id, AI_STOPPED)
    return {"attempt_id": attempt_id, "state": AttemptState.STOPPED_AT_CAP.value, "recipe_version": None}


def _report(attempt_id: int, stopped_because: str, result: LoopResult | None = None) -> dict:
    """What the attempt tried (SET-9). Steps carry no prompt, no answer text and no query string."""
    return {
        "stopped_because": stopped_because,
        "budget_cap": None if result is None else result.budget_cap,
        "steps": [] if result is None else result.steps,
        "spent_usd": str(attempt_spent(attempt_id)),
    }


def _get_attempt(attempt_id: int) -> dict | None:
    with connection() as conn:
        return conn.execute("SELECT * FROM ai_attempts WHERE id = %s", (attempt_id,)).fetchone()


def _finish_attempt(attempt_id: int, state: AttemptState, report: dict, recipe_id: int | None = None) -> None:
    with connection() as conn:
        conn.execute(
            "UPDATE ai_attempts SET state = %s, report = %s, recipe_id = %s, finished_at = now()"
            " WHERE id = %s",
            (AttemptState(state), Jsonb(report), recipe_id, attempt_id),
        )


def _leave_setting_up(site_id: int, reason: str) -> None:
    """A site still `setting_up` goes back to `registered`. A site in any other state is left as it is."""
    with connection() as conn:
        conn.execute(
            "UPDATE sites SET state = %s, state_reason = %s, updated_at = now() WHERE id = %s AND state = %s",
            (SiteState.REGISTERED, reason, site_id, SiteState.SETTING_UP),
        )
