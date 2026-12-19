# T-301 · API: recipes

| | |
| --- | --- |
| Milestone | 3 · Stage S1 complete |
| Stage | S1 |
| Depends on | T-007, T-203, T-209, T-211 |
| Requirements | SET-1, SET-2, RCP-1 |
| Design | SDD 10.1, 10.3, 12.9 |
| Size | Medium |
| Network | No |

## Goal

Let Job Engine load a recipe, read it with its sample, and approve or reject it.

## Files

- Create: `src/api_models.py`, `tests/test_api_recipes.py`
- Change: `src/api.py`, `src/tasks.py` (add `open_task`)

## Build

### Errors, used by every later API ticket

In `src/api_models.py`:

```python
OwnerId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]

class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: list[str] | None = None): ...
```

In `src/api.py`, add two exception handlers:

| Raised | Answer |
| --- | --- |
| `ApiError` | Its status, with body `{"error": code, "message": message, "details": [...]}` |
| FastAPI's `RequestValidationError` | 400, with body `{"error": "invalid_request", "message": "The request is not valid.", "details": [...]}`. Each detail is `"<field path>: <message>"`. Never include the value that was sent |

Codes used in this project: `invalid_request` (400), `unauthorized` (401, from T-007), `not_found` (404), `conflict` (409), `recipe_invalid` (422).

### Shapes

```python
class LoadRecipeRequest(BaseModel):      # extra="forbid"
    owner_id: OwnerId
    recipe: dict[str, Any]

class RecipeOut(BaseModel):
    site_id: int
    version: int
    state: RecipeState
    origin: RecipeOrigin
    proven: bool
    recipe: dict[str, Any]
    sample: dict[str, Any] | None
    validation: dict[str, Any] | None
    created_at: datetime
    decided_at: datetime | None
    task_id: int | None = None

class DecisionRequest(BaseModel):        # extra="forbid"
    owner_id: OwnerId
    approve: bool

class DecisionOut(BaseModel):
    site_id: int
    version: int
    state: RecipeState
    site_state: SiteState
    task_id: int | None
```

### `src/tasks.py`

```python
def open_task(site_id: int, kind: TaskKind) -> dict | None: ...   # a queued or running task, if any
```

### Routes, all on the `v1` router

One helper used by every site route: `require_watch(site_id, owner_id)` raises `ApiError(404, "not_found", "Not found.")` when `owner_watches_site` is false. The answer is the same whether the site is missing or belongs to someone else.

**`POST /v1/sites/{site_id}/recipes`**, status 201, returns `RecipeOut`:
1. `require_watch`.
2. `errors = recipe_errors(body.recipe)`. If any: `ApiError(422, "recipe_invalid", "The recipe breaks the format rules.", errors)`.
3. If `open_task(site_id, TaskKind.SAMPLE)` exists: `ApiError(409, "conflict", "A sample is already running for this site.")`.
4. `save_recipe(site_id, parse_recipe(body.recipe), RecipeOrigin.HAND)`. A `ValueError` becomes `ApiError(422, "recipe_invalid", ..., [str(error)])`.
5. `task_id = enqueue(TaskKind.SAMPLE, site_id, {"version": version})`.
6. Return the recipe with `task_id`.

**`GET /v1/sites/{site_id}/recipes/{version}?owner_id=...`**, returns `RecipeOut`:
`require_watch`, then `get_recipe`. A missing version is 404.

**`POST /v1/sites/{site_id}/recipes/{version}/decision`**, returns `DecisionOut`:
1. `require_watch`. A missing version is 404.
2. A recipe that is not `proposed`: 409, "This recipe is not waiting for a decision."
3. `approve` is true and the recipe has no `sample` yet: 409, "The sample is not ready yet."
4. `decide_recipe(site_id, version, body.approve, body.owner_id)`.
5. On approval: `task_id = enqueue(TaskKind.COLLECT, site_id)`. On rejection `task_id` is `None`.

Route functions are plain `def`, not `async def`. They never fetch a website.

## Tests

`TestClient`, the `db` fixture, a token set through `monkeypatch`, and `SCRAPER_RUN_WORKER=false`. Create the site and a watch for owner `u1` with the helpers from T-202. Use the `simple_html` fixture recipe as a dict.

- Loading a valid recipe returns 201, version 1, state `proposed`, and a `task_id`. A `sample` task exists for the site.
- Loading for owner `u2` (no watch) returns 404. Loading for site 9999 returns 404, with the same body.
- A recipe with an unknown key returns 422, and `details` names the key.
- A recipe whose start URL is on another host returns 422.
- A second load while the sample task is open returns 409.
- A body without `owner_id` returns 400, and the body contains no value from the request.
- `GET` returns the recipe. Before the sample ran, `sample` is `null`.
- Approving before a sample exists returns 409.
- After `store_sample(...)`: approving returns `state: active`, `site_state: active`, and a `task_id` of a `collect` task.
- Approving again returns 409.
- Rejecting a fresh proposed version returns `state: rejected` and `task_id: null`.
- Every route returns 401 without a token.

## Done when

- [ ] `uv run pytest tests/test_api_recipes.py tests/test_api_auth.py` passes
- [ ] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Creating sites and watches through the API (T-413)
- Refusing approval when checks failed (T-407)
- Rollback (T-601)
