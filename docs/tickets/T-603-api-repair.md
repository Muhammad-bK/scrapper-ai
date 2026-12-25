# T-603 · API: start a repair

| | |
| --- | --- |
| Milestone | 6 · Repair, status and deployment |
| Stage | R1 |
| Depends on | T-602, T-414, T-511 |
| Requirements | REP-1, SET-3 |
| Design | SDD 14, 10.1 |
| Size | Small |
| Network | No |

## Goal

Let a user start a repair from Job Engine, with the same permission step as a first set-up.

## Files

- Change: `src/api.py`, `src/api_models.py`, `docs/openapi.json`, `tests/test_isolation.py`
- Create: `tests/test_api_repair.py`

## Build

**`POST /v1/sites/{site_id}/repair`**, status 202. The body is `StartSetupRequest` and the answer is `StartSetupOut`, both from T-414.

1. `require_watch`.
2. `max_cost_usd` above the cap per attempt: 400.
3. `start_repair(...)`. A `ValueError` gives 409 with its message.

The attempt is read with the route that already exists: `GET /v1/sites/{site_id}/attempts/{attempt_id}`. Its `kind` is `repair`.

Extend the offer route of T-414, `GET /v1/sites/{site_id}/setup`, with one field: `mode`, which is `setup` when the site has no active recipe and `repair` when it has one. `can_start` then follows the rule of the matching start function.

Add the route to `CASES` in `tests/test_isolation.py`. Run `export-openapi` and commit the file.

## Tests

With the `db` fixture, a site with an active recipe in state `needs_attention`, prices set.

- The offer shows `mode: repair` and `can_start: true`.
- Starting returns 202, and an attempt of kind `repair` with a `repair` task exists.
- The site's state and active recipe are unchanged by the call.
- A body without `max_cost_usd` returns 400.
- A cost above the cap returns 400.
- Starting twice returns 409.
- A site with no active recipe returns 409, and its offer shows `mode: setup`.
- Owner `u2` gets 404.
- After `run_repair` with a `FakeAi`: the attempt route shows `succeeded` and `kind: repair`.

## Done when

- [x] `uv run pytest tests/test_api_repair.py tests/test_isolation.py tests/test_contract.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Any change to the repair logic
