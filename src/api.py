"""The HTTP service Job Engine calls (SDD 10).

Start it with `uv run uvicorn src.api:app --host 127.0.0.1 --port 8100`.
"""

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, nullcontext
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from src.api_models import (
    ApiError,
    AttemptOut,
    CostOut,
    DecisionOut,
    DecisionRequest,
    HealthOut,
    HeldBackOut,
    LoadRecipeRequest,
    OwnerId,
    OwnerRemovedOut,
    OwnerRequest,
    PullOut,
    RecipeListOut,
    RecipeOut,
    RecipeSummary,
    RegisterSiteOut,
    RegisterSiteRequest,
    RunOut,
    RunsOut,
    SetupOfferOut,
    SitesOut,
    SiteStatusOut,
    SiteSwitchOut,
    StartSetupOut,
    StartSetupRequest,
    StopAllOut,
    TaskOut,
    UpdateWatchRequest,
    WatchOut,
)
from src.auth import require_service_token
from src.budget import attempt_spent, cost_overview, month_totals, price_for
from src.config import get_settings
from src.db import connection
from src.delivery import pull
from src.logsafe import protect_access_log
from src.migrate import migrate
from src.models import AttemptKind, RecipeOrigin, RecipeState, SiteState, TaskKind, VacancyEvent
from src.recipe_io import parse_recipe, recipe_errors
from src.recipes import (
    decide_recipe,
    failed_checks,
    get_active_recipe,
    get_recipe,
    list_recipes,
    rollback_recipe,
    save_recipe,
)
from src.repair import REPAIRABLE_STATES, start_repair
from src.runs import get_run
from src.setup_flow import start_setup
from src.sites import (
    delete_watch,
    get_site,
    owner_watches_site,
    record_match,
    register_site,
    remove_owner,
    set_site_stopped,
    set_stop_all,
    update_watch,
)
from src.status import VERSION, full_health, owner_sites, site_runs, site_status
from src.tasks import enqueue, get_task, open_task
from src.vacancies import held_back
from src.worker import start_in_background, stop_background

_ERRORS = {
    401: ("unauthorized", "The token is missing or wrong."),
    404: ("not_found", "Not found."),
}
_OTHER_ERROR = ("invalid_request", "The request is not valid.")
_MAX_DETAIL_CHARS = 300
_NOT_WAITING = "This recipe is not waiting for a decision."
_ABOVE_CAP = "The maximum cost is above the limit per attempt."


class _ShutdownSteps(AsyncExitStack):
    """The context manager the lifespan hands Starlette: leaving it runs the plain callbacks pushed on it.

    Starlette merges whatever entering it gives into the app state, so entering must give None, not the
    stack itself. `__aenter__` is a plain method that returns nullcontext's awaitable of None, so the
    service still has no async code of its own (AGENTS.md).
    """

    def __aenter__(self) -> Awaitable[None]:
        return nullcontext().__aenter__()


# Starlette calls the lifespan once at start-up, before the first request, and enters what it returns;
# it leaves it at shut-down. Start-up runs here as plain code: the migration, then the worker threads,
# whose stop is pushed as a plain callback that Starlette's `async with` runs at shut-down.
def lifespan(app: FastAPI) -> AbstractAsyncContextManager[None]:
    migrate()
    shutdown = _ShutdownSteps()
    if get_settings().scraper_run_worker:
        threads, stop = start_in_background()
        shutdown.callback(stop_background, threads, stop)
    return shutdown


# Uvicorn's access log would otherwise record owner ids and query strings (rules 12 and 15).
protect_access_log()

# The documentation pages are off, so /health is the only path that answers without a token.
app = FastAPI(
    title="Job Scraper",
    version=VERSION,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


@app.exception_handler(HTTPException)
def http_error(request: Request, exc: HTTPException) -> JSONResponse:
    code, message = _ERRORS.get(exc.status_code, _OTHER_ERROR)
    return JSONResponse(
        {"error": code, "message": message, "details": []},
        status_code=exc.status_code,
        headers=exc.headers,
    )


@app.exception_handler(ApiError)
def api_error(request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(
        {"error": exc.code, "message": exc.message, "details": exc.details}, status_code=exc.status
    )


@app.exception_handler(RequestValidationError)
def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """400, not FastAPI's 422. Each detail names the field and the rule, never the value that was sent."""
    details = [_one_line(f"{_field_path(error['loc'])}: {error['msg']}") for error in exc.errors()]
    code, message = _OTHER_ERROR
    return JSONResponse({"error": code, "message": message, "details": details}, status_code=400)


def _field_path(loc: tuple | list) -> str:
    return ".".join(str(part) for part in loc) or "request"


def _one_line(text: str) -> str:
    # A field path can hold a key the caller chose, so no line breaks or control codes get through.
    printable = "".join(char if char.isprintable() else " " for char in text)
    return " ".join(printable.split())[:_MAX_DETAIL_CHARS]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": VERSION}


v1 = APIRouter(prefix="/v1", dependencies=[Depends(require_service_token)])


@v1.get("/ping")
def ping() -> dict[str, bool]:
    return {"pong": True}


@v1.get("/health/full")
def read_full_health() -> HealthOut:
    """Whether the database, the scheduler and the queue work. Totals only (OPS-5)."""
    return HealthOut(**full_health())


def require_watch(site_id: int, owner_id: str) -> None:
    """404 unless the owner watches the site. A missing site and someone else's site look the same."""
    if not owner_watches_site(site_id, owner_id):
        raise ApiError(404, "not_found", "Not found.")


def _recipe_or_404(site_id: int, version: int) -> dict:
    row = get_recipe(site_id, version)
    if row is None:
        raise ApiError(404, "not_found", "Not found.")
    return row


def _recipe_out(row: dict, task_id: int | None = None) -> RecipeOut:
    return RecipeOut(**{key: row[key] for key in RecipeOut.model_fields if key in row},
                     recipe=row["body"], task_id=task_id)


@v1.post(
    "/sites",
    status_code=201,
    responses={200: {"model": RegisterSiteOut, "description": "The site was already known."}},
)
def register(body: RegisterSiteRequest, response: Response) -> RegisterSiteOut:
    """Add a careers URL and this owner's watch on it. A site already held is reused (REG-1, REG-5)."""
    try:
        result = register_site(
            body.owner_id, body.url, body.name, body.criteria, body.extra_hosts, body.interval_seconds
        )
    except ValueError as exc:
        raise ApiError(400, "invalid_request", str(exc)) from exc
    if result["already_known"]:
        response.status_code = 200
    return RegisterSiteOut(**result)


@v1.post("/sites/{site_id}/recipes", status_code=201)
def load_recipe(site_id: int, body: LoadRecipeRequest) -> RecipeOut:
    """Store a hand-written recipe as the next proposed version and queue its sample (SET-1, RCP-1)."""
    require_watch(site_id, body.owner_id)
    errors = recipe_errors(body.recipe)
    if errors:
        raise ApiError(422, "recipe_invalid", "The recipe breaks the format rules.", errors)
    if open_task(site_id, TaskKind.SAMPLE) is not None:
        raise ApiError(409, "conflict", "A sample is already running for this site.")
    try:
        row = save_recipe(site_id, parse_recipe(body.recipe), RecipeOrigin.HAND)
    except ValueError as exc:
        raise ApiError(422, "recipe_invalid", "The recipe breaks the format rules.", [str(exc)]) from exc
    task_id = enqueue(TaskKind.SAMPLE, site_id, {"version": row["version"]})
    return _recipe_out(row, task_id)


@v1.get("/sites/{site_id}/recipes/{version}")
def read_recipe(site_id: int, version: int, owner_id: Annotated[OwnerId, Query()]) -> RecipeOut:
    """One recipe version with its state, its sample and its check report."""
    require_watch(site_id, owner_id)
    return _recipe_out(_recipe_or_404(site_id, version))


@v1.post("/sites/{site_id}/recipes/{version}/decision")
def decide(site_id: int, version: int, body: DecisionRequest) -> DecisionOut:
    """Approve or reject a proposed version (SET-2).

    Approval needs a stored sample whose checks did not fail (SDD 12.9). Rejecting is always allowed.
    """
    require_watch(site_id, body.owner_id)
    row = _recipe_or_404(site_id, version)
    if row["state"] != RecipeState.PROPOSED:
        raise ApiError(409, "conflict", _NOT_WAITING)
    if body.approve and row["sample"] is None:
        raise ApiError(409, "conflict", "The sample is not ready yet.")
    if body.approve and failed_checks(row):
        raise ApiError(409, "conflict", "This recipe failed its checks and cannot be approved.")
    try:
        decided = decide_recipe(site_id, version, body.approve, body.owner_id)
    except ValueError as exc:
        # Another call got there between the check above and the site lock inside decide_recipe.
        _recipe_or_404(site_id, version)
        raise ApiError(409, "conflict", _NOT_WAITING) from exc
    return _decision_out(site_id, decided, collect=body.approve)


def _decision_out(site_id: int, decided: dict, collect: bool) -> DecisionOut:
    """The answer to a decision or a rollback. A recipe that went live gets its first collection queued."""
    task_id = None
    if collect:
        task_id = enqueue(TaskKind.COLLECT, site_id)
        if task_id is None:
            # A collection was already queued for the site: that one is the first collection.
            task = open_task(site_id, TaskKind.COLLECT)
            task_id = task["id"] if task else None
    site = get_site(site_id)
    return DecisionOut(
        site_id=site_id,
        version=decided["version"],
        state=decided["state"],
        site_state=site["state"],
        task_id=task_id,
    )


@v1.get("/sites/{site_id}/recipes")
def read_recipes(site_id: int, owner_id: Annotated[OwnerId, Query()]) -> RecipeListOut:
    """The site's recipe versions, newest first (RCP-8)."""
    require_watch(site_id, owner_id)
    return RecipeListOut(recipes=[
        RecipeSummary(**{key: row[key] for key in RecipeSummary.model_fields})
        for row in list_recipes(site_id)
    ])


@v1.post("/sites/{site_id}/recipes/{version}/rollback")
def rollback(site_id: int, version: int, body: OwnerRequest) -> DecisionOut:
    """Make a version that was live before live again (RCP-8)."""
    require_watch(site_id, body.owner_id)
    _recipe_or_404(site_id, version)
    try:
        restored = rollback_recipe(site_id, version, body.owner_id)
    except ValueError as exc:
        raise ApiError(409, "conflict", str(exc)) from exc
    return _decision_out(site_id, restored, collect=True)


@v1.post("/sites/{site_id}/collections", status_code=202)
def start_collection(site_id: int, body: OwnerRequest) -> dict[str, int]:
    """Queue a collection of the site now (COL-1, COL-5)."""
    require_watch(site_id, body.owner_id)
    if get_active_recipe(site_id) is None:
        raise ApiError(409, "conflict", "This site has no approved recipe.")
    task_id = enqueue(TaskKind.COLLECT, site_id)
    if task_id is None:
        raise ApiError(409, "conflict", "A collection is already queued for this site.")
    return {"task_id": task_id}


def _switch_site(site_id: int, owner_id: str, stopped: bool) -> SiteSwitchOut:
    require_watch(site_id, owner_id)
    set_site_stopped(site_id, stopped)
    return SiteSwitchOut(site_id=site_id, stopped=stopped)


@v1.post("/sites/{site_id}/stop")
def stop_site(site_id: int, body: OwnerRequest) -> SiteSwitchOut:
    """Stop one site. A running collection stops at its next page (COL-9)."""
    return _switch_site(site_id, body.owner_id, True)


@v1.post("/sites/{site_id}/resume")
def resume_site(site_id: int, body: OwnerRequest) -> SiteSwitchOut:
    """Lift one site's stop."""
    return _switch_site(site_id, body.owner_id, False)


# Release 1: the user is also the operator, so the service token alone opens these two.
@v1.post("/stop-all")
def stop_all() -> StopAllOut:
    """Stop all collection (COL-9)."""
    set_stop_all(True)
    return StopAllOut(stop_all=True)


@v1.post("/resume-all")
def resume_all() -> StopAllOut:
    """Lift the service-wide stop. A site's own stop stays."""
    set_stop_all(False)
    return StopAllOut(stop_all=False)


def _why_no_start(
    site: dict, mode: AttemptKind, site_month_left: Decimal, total_month_left: Decimal
) -> str | None:
    """The plain reason a set-up or a repair cannot start now, or None when it can."""
    repair = mode == AttemptKind.REPAIR
    what = "repair" if repair else "set-up"
    if not repair and site["state"] == SiteState.SETTING_UP:
        return "A set-up is already running for this site."
    if site["state"] not in (REPAIRABLE_STATES if repair else (SiteState.REGISTERED,)):
        return f"{what.capitalize()} cannot start while the site is in the state '{site['state']}'."
    if repair and open_task(site["id"], TaskKind.REPAIR) is not None:
        return "A repair is already running for this site."
    if not repair and (site["assessment"] or {}).get("supported") is not True:
        return "The site has not been assessed as supported."
    if price_for(get_settings().llm_model) is None:
        return f"The price of the AI model is not set, so {what} cannot start."
    if site_month_left <= 0:
        return "This site's AI budget for the month is used up."
    if total_month_left <= 0:
        return "The AI budget for the month is used up."
    return None


@v1.get("/sites/{site_id}/setup")
def read_setup_offer(site_id: int, owner_id: Annotated[OwnerId, Query()]) -> SetupOfferOut:
    """What a set-up or repair may cost at most, and whether it can start: shown before asking (SET-3)."""
    require_watch(site_id, owner_id)
    settings = get_settings()
    site_left = max(Decimal(0), settings.ai_cap_site_month_usd - month_totals(site_id)["spent_usd"])
    total_left = max(Decimal(0), settings.ai_cap_total_month_usd - month_totals()["spent_usd"])
    mode = AttemptKind.SETUP if get_active_recipe(site_id) is None else AttemptKind.REPAIR
    reason = _why_no_start(get_site(site_id), mode, site_left, total_left)
    return SetupOfferOut(
        site_id=site_id,
        mode=mode,
        can_start=reason is None,
        reason=reason,
        cap_usd=settings.ai_cap_attempt_usd,
        site_month_left_usd=site_left,
        total_month_left_usd=total_left,
    )


def _start_paid_work(
    start: Callable[[int, str, Decimal, str | None], tuple[int, int]], site_id: int, body: StartSetupRequest
) -> StartSetupOut:
    """The permission step of set-up and repair: watched site, cost under the cap, then start."""
    require_watch(site_id, body.owner_id)
    cap = get_settings().ai_cap_attempt_usd
    if body.max_cost_usd > cap:
        raise ApiError(400, "invalid_request", _ABOVE_CAP)
    try:
        attempt_id, task_id = start(site_id, body.owner_id, body.max_cost_usd, body.hint)
    except ValueError as exc:
        raise ApiError(409, "conflict", str(exc)) from exc
    return StartSetupOut(attempt_id=attempt_id, task_id=task_id, max_cost_usd=body.max_cost_usd, cap_usd=cap)


@v1.post("/sites/{site_id}/setup", status_code=202)
def request_setup(site_id: int, body: StartSetupRequest) -> StartSetupOut:
    """Allow AI set-up up to the stated maximum cost and queue it (SET-3, SET-8)."""
    return _start_paid_work(start_setup, site_id, body)


@v1.post("/sites/{site_id}/repair", status_code=202)
def request_repair(site_id: int, body: StartSetupRequest) -> StartSetupOut:
    """Allow a repair up to the stated maximum cost and queue it (REP-1, SET-3)."""
    return _start_paid_work(start_repair, site_id, body)


@v1.get("/sites/{site_id}/attempts/{attempt_id}")
def read_attempt(site_id: int, attempt_id: int, owner_id: Annotated[OwnerId, Query()]) -> AttemptOut:
    """What one attempt tried and spent (SET-9, SET-10). The hint and who asked are never read."""
    require_watch(site_id, owner_id)
    with connection() as conn:
        row = conn.execute(
            "SELECT a.id, a.site_id, a.kind, a.state, a.max_cost_usd, a.calls, a.fetches, a.report,"
            " a.started_at, a.finished_at, r.version AS recipe_version"
            " FROM ai_attempts a LEFT JOIN recipes r ON r.id = a.recipe_id"
            " WHERE a.id = %s AND a.site_id = %s",
            (attempt_id, site_id),
        ).fetchone()
    if row is None:
        raise ApiError(404, "not_found", "Not found.")
    return AttemptOut(
        attempt_id=row["id"],
        spent_usd=attempt_spent(attempt_id),
        **{key: row[key] for key in AttemptOut.model_fields if key in row},
    )


@v1.get("/costs")
def read_costs(owner_id: Annotated[OwnerId, Query()], month: str | None = None) -> CostOut:
    """AI cost per watched site and for the service in one month (OPS-4, SET-10)."""
    try:
        overview = cost_overview(owner_id, month)
    except ValueError as exc:
        raise ApiError(400, "invalid_request", str(exc)) from exc
    return CostOut(**overview)


@v1.get("/tasks/{task_id}")
def read_task(task_id: int, owner_id: Annotated[OwnerId, Query()]) -> TaskOut:
    """A task's state and result. A task with no site belongs to no owner."""
    row = get_task(task_id)
    if row is None or row["site_id"] is None:
        raise ApiError(404, "not_found", "Not found.")
    require_watch(row["site_id"], owner_id)
    return TaskOut(task_id=row["id"], **{key: row[key] for key in TaskOut.model_fields if key in row})


@v1.get("/runs/{run_id}")
def read_run(run_id: int, owner_id: Annotated[OwnerId, Query()]) -> RunOut:
    """The record of one run (OPS-2)."""
    row = get_run(run_id)
    if row is None:
        raise ApiError(404, "not_found", "Not found.")
    require_watch(row["site_id"], owner_id)
    return RunOut(run_id=row["id"], **{key: row[key] for key in RunOut.model_fields if key in row})


@v1.get("/watches/{watch_id}/vacancies")
def pull_vacancies(
    watch_id: int,
    owner_id: Annotated[OwnerId, Query()],
    cursor: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> PullOut:
    """One watch's matching vacancies after a cursor (DEL-3, DEL-4, DEL-5)."""
    result = pull(watch_id, owner_id, cursor, limit)
    if result is None:
        raise ApiError(404, "not_found", "Not found.")
    if any(vacancy["event"] == VacancyEvent.NEW for vacancy in result.vacancies):
        record_match(watch_id, datetime.now(UTC))  # for the pause suggestion (COL-10)
    return PullOut(**result.model_dump())


@v1.get("/watches/{watch_id}/held-back")
def read_held_back(
    watch_id: int,
    owner_id: Annotated[OwnerId, Query()],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> HeldBackOut:
    """The titles the watch's filter did not send, and why (DEL-7)."""
    result = held_back(watch_id, owner_id, limit, offset)
    if result is None:
        raise ApiError(404, "not_found", "Not found.")
    return HeldBackOut(**result)


@v1.patch("/watches/{watch_id}")
def change_watch(watch_id: int, body: UpdateWatchRequest) -> WatchOut:
    """Change what a watch shares or how often, or pause and resume it (REG-6, COL-6, DEL-1)."""
    result = update_watch(
        watch_id,
        body.owner_id,
        criteria=body.criteria,
        interval_seconds=body.interval_seconds,
        clear_interval=body.clear_interval,
        status=body.status,
    )
    if result is None:
        raise ApiError(404, "not_found", "Not found.")
    return WatchOut(**result)


@v1.delete("/watches/{watch_id}", status_code=204)
def remove_watch(watch_id: int, owner_id: Annotated[OwnerId, Query()]) -> None:
    """Remove a watch and its criteria (PRV-2)."""
    if not delete_watch(watch_id, owner_id):
        raise ApiError(404, "not_found", "Not found.")


@v1.delete("/owners/{owner_id}")
def delete_owner(owner_id: OwnerId) -> OwnerRemovedOut:
    """Remove everything held for one owner. An unknown owner answers with zeros (PRV-2)."""
    return OwnerRemovedOut(**remove_owner(owner_id))


@v1.get("/sites")
def list_sites(owner_id: Annotated[OwnerId, Query()]) -> SitesOut:
    """Every site this owner watches, with its status (OPS-3)."""
    return SitesOut(sites=owner_sites(owner_id))


@v1.get("/sites/{site_id}")
def read_site(site_id: int, owner_id: Annotated[OwnerId, Query()]) -> SiteStatusOut:
    """One site's status: state, last run, recipe versions and cost (OPS-3, REL-2)."""
    status = site_status(site_id, owner_id)
    if status is None:
        raise ApiError(404, "not_found", "Not found.")
    return SiteStatusOut(**status)


@v1.get("/sites/{site_id}/runs")
def read_site_runs(
    site_id: int,
    owner_id: Annotated[OwnerId, Query()],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> RunsOut:
    """The site's latest runs, newest first (OPS-2)."""
    require_watch(site_id, owner_id)
    return RunsOut(runs=[
        RunOut(run_id=row["id"], **{key: row[key] for key in RunOut.model_fields if key in row})
        for row in site_runs(site_id, limit)
    ])


# Keep this last: every route on v1 is declared above it.
app.include_router(v1)
