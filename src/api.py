"""The HTTP service Job Engine calls (SDD 10).

Start it with `uv run uvicorn src.api:app --host 127.0.0.1 --port 8100`.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from src.auth import require_service_token
from src.migrate import migrate

VERSION = "0.1.0"

_ERRORS = {
    401: ("unauthorized", "The token is missing or wrong."),
    404: ("not_found", "Not found."),
}
_OTHER_ERROR = ("invalid_request", "The request is not valid.")


# Starlette takes the lifespan only as an async context manager. It runs once, before the first request.
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    migrate()
    yield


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


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": VERSION}


v1 = APIRouter(prefix="/v1", dependencies=[Depends(require_service_token)])


@v1.get("/ping")
def ping() -> dict[str, bool]:
    return {"pong": True}


# Keep this last: every route on v1 is declared above it.
app.include_router(v1)
