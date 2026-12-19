# T-007 · API skeleton, health and service token

| | |
| --- | --- |
| Milestone | 0 · Foundation |
| Stage | S1 |
| Depends on | T-002, T-003, T-005 |
| Requirements | SEC-7 |
| Design | SDD 10 |
| Size | Small |
| Network | No |

## Goal

Start a FastAPI service that answers `GET /health` and refuses every `/v1` call without a valid service token.

## Files

- Create: `src/api.py`, `src/auth.py`, `tests/test_api_auth.py`

## Build

### `src/auth.py`

```python
def require_service_token(authorization: str | None = Header(default=None)) -> None: ...
```

- Read `get_settings().scraper_service_tokens`.
- The header must be `Bearer <token>`. Compare `<token>` with each configured token using `hmac.compare_digest`.
- No header, a wrong shape, a wrong token, or no configured token at all: raise `HTTPException(401, "Unauthorized")`. The handler below turns it into the project's error body.
- Never log the header or the tokens.

### `src/api.py`

- `app = FastAPI(title="Job Scraper", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)`. The built-in documentation pages are off, so `/health` is the only path that answers without a token. `app.openapi()` still works for the contract file (T-305).
- An exception handler for `starlette.exceptions.HTTPException` answers with the same status and the body `{"error": <code>, "message": <sentence>, "details": []}`:

| Status | `error` | `message` |
| --- | --- | --- |
| 401 | `unauthorized` | `The token is missing or wrong.` |
| 404 | `not_found` | `Not found.` |
| any other | `invalid_request` | `The request is not valid.` |

- `GET /health` returns `{"status": "ok", "version": "0.1.0"}`. It needs no token and does not touch the database.
- `v1 = APIRouter(prefix="/v1", dependencies=[Depends(require_service_token)])`, included in `app`. Later tickets add their routes to `v1`.
- `GET /v1/ping` returns `{"pong": true}`. It is a permanent route: Job Engine uses it to check that its token works.
- A `lifespan` function calls `migrate()` once when the service starts.

The service is started with `uv run uvicorn src.api:app --host 127.0.0.1 --port 8100`.

## Tests

Use `fastapi.testclient.TestClient` and the `db` fixture. Set `SCRAPER_SERVICE_TOKENS` with `monkeypatch`, then call `reset_settings_cache()`.

- `GET /health` returns 200 with no header.
- `GET /v1/ping` with no header returns 401 with the body `{"error": "unauthorized", "message": "The token is missing or wrong.", "details": []}`.
- `GET /docs`, `GET /redoc` and `GET /openapi.json` return 404 with `error == "not_found"`.
- `GET /v1/ping` with `Authorization: Bearer wrong` returns 401.
- `GET /v1/ping` with `Authorization: wrong-shape` returns 401.
- With tokens `"old,new"`, both `Bearer old` and `Bearer new` return 200.
- With no token configured, even `Bearer ` returns 401.

## Done when

- [ ] `uv run pytest tests/test_api_auth.py` passes
- [ ] `uv run ruff check src tests` reports no problems
- [ ] `uv run uvicorn src.api:app --host 127.0.0.1 --port 8100` starts, and `GET http://127.0.0.1:8100/health` answers

## Not in this ticket

- Any other `/v1` route
- The worker (T-212)
- Listening on any address other than `127.0.0.1`
