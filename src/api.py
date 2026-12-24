"""The HTTP service Job Engine calls (SDD 10).

Start it with `uv run uvicorn src.api:app --host 127.0.0.1 --port 8100`.
"""

from collections.abc import Awaitable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, nullcontext
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from src.api_models import (
    ApiError,
    DecisionOut,
    DecisionRequest,
    LoadRecipeRequest,
    OwnerId,
    OwnerRequest,
    PullOut,
    RecipeOut,
    RegisterSiteOut,
    RegisterSiteRequest,
    RunOut,
    TaskOut,
)
from src.auth import require_service_token
from src.config import get_settings
from src.delivery import pull
from src.migrate import migrate
from src.models import RecipeOrigin, RecipeState, TaskKind
from src.recipe_io import parse_recipe, recipe_errors
from src.recipes import decide_recipe, failed_checks, get_active_recipe, get_recipe, save_recipe
from src.runs import get_run
from src.sites import get_site, owner_watches_site, register_site
from src.tasks import enqueue, get_task, open_task
from src.worker import start_in_background, stop_background

VERSION = "0.1.0"

_ERRORS = {
    401: ("unauthorized", "The token is missing or wrong."),
    404: ("not_found", "Not found."),
}
_OTHER_ERROR = ("invalid_request", "The request is not valid.")
_MAX_DETAIL_CHARS = 300
_NOT_WAITING = "This recipe is not waiting for a decision."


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
    task_id = None
    if body.approve:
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
    return PullOut(**result.model_dump())


# Keep this last: every route on v1 is declared above it.
app.include_router(v1)
