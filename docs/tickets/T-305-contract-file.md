# T-305 · Contract file and its test

| | |
| --- | --- |
| Milestone | 3 · Stage S1 complete |
| Stage | S1 |
| Depends on | T-301, T-302, T-303, T-304 |
| Requirements | DEL-5, DEL-6 (the contract Job Engine builds against) |
| Design | SDD 10.2, 18 |
| Size | Small |
| Network | No |

## Goal

Keep a written copy of the service interface in the repository, and fail a test when the code and the copy drift apart.

## Files

- Create: `docs/openapi.json`, `tests/test_contract.py`
- Change: `src/cli.py` (add `export-openapi`)

## Build

1. Add the command `export-openapi` with the option `--out` (default `docs/openapi.json`). It writes `app.openapi()` as JSON with `indent=2`, `sort_keys=True` and a final newline.
2. Run it once and commit `docs/openapi.json`.
3. `tests/test_contract.py`:
   - `test_contract_matches_code`: load `docs/openapi.json` and compare it with `app.openapi()`. On a difference, fail with this message: `The interface changed. Run: uv run python -m src.cli export-openapi, then review the diff of docs/openapi.json.`
   - `test_every_v1_route_needs_a_token`: for every path that starts with `/v1`, a request with no header returns 401. Use a dummy value for path parts.
   - `test_health_is_open`: `/health` is the only path that answers without a token.
   - `test_pull_shape`: in the contract, the properties of `VacancyOut` are exactly the keys of the example in SDD 10.2. Keep that list of keys in the test.

From now on, every ticket that adds or changes a route also runs `export-openapi` and commits the new file.

## Tests

The four tests above.

## Done when

- [ ] `uv run pytest tests/test_contract.py` passes
- [ ] `docs/openapi.json` is committed, and running `export-openapi` again changes nothing
- [ ] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Changing any route
- Generating client code for Job Engine. Job Engine writes its own small client from this file
