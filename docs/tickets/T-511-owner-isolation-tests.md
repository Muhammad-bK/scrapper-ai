# T-511 · Owner isolation tests

| | |
| --- | --- |
| Milestone | 5 · Schedule and life cycle |
| Stage | R1 |
| Depends on | T-508, T-509, T-510, T-414 |
| Requirements | SEC-13, PRV-1 |
| Design | SDD 10 |
| Size | Medium |
| Network | No |

## Goal

Prove, for every route, that one owner can never read or change another owner's watch, criteria or site. And make sure a new route cannot be added without such a proof.

## Files

- Create: `tests/test_isolation.py`
- Change: nothing under `src/`. If a test fails, stop and report the route. Fix it in its own ticket

## Build

Set-up for the whole file: two sites. Owner `alice-marker` watches site A, with criteria that contain the word `secretcriterion`. Owner `bob-marker` watches site B. Site A has an active recipe, vacancies, a run, a task and an AI attempt.

### 1. A table of every route

Keep one list in the test file: for each `/v1` route, how to call it as Bob against **Alice's** site, watch, run, task, recipe or attempt.

```python
CASES = [
    ("GET",  "/v1/sites/{site_a}/recipes/1", {"owner_id": BOB}, None),
    ("POST", "/v1/sites/{site_a}/collections", None, {"owner_id": BOB}),
    ...
]
```

For every case: the answer is 404, its body is the standard `not_found` body, and nothing in the database changed. Check "nothing changed" by comparing a snapshot of the `sites`, `watches`, `recipes`, `tasks` and `vacancies` tables before and after.

### 2. The table is complete

Read every `/v1` path and method from `app.openapi()`. Each must be in `CASES`, or in a short list `NOT_OWNER_SCOPED` with a reason next to it. Start that list with: `/v1/ping`, `/v1/stop-all`, `/v1/resume-all`, `POST /v1/sites` (it creates, and is tested in point 4) and `DELETE /v1/owners/{owner_id}`. A later ticket may add a route to this list only when the route takes no site, watch, run, task, recipe or attempt id. It must then also add the route to point 4.

A route that is in neither list fails the test with this message: `Add an isolation case for <method> <path> to tests/test_isolation.py.`

### 3. The same answer for "not yours" and "not there"

For each case, call the route once more with an id that does not exist. The status and the body must be the same as for Alice's resource. An owner cannot learn what exists.

### 4. Nothing leaks in good answers

Call every route as Bob against **his own** resources, and as Bob registering site A's URL (which makes him a second watcher). In every answer body: neither `alice-marker` nor `secretcriterion` appears.

### 5. Shared data stays shared, private data stays private

After Bob registered site A: Bob's pull uses Bob's criteria only. Changing Alice's criteria does not change what Bob receives. (The site status route arrives in T-604, which adds its own check here.)

### 6. Logs

Run the calls of points 1 and 4 with log capture on (`caplog`). Neither marker appears in any log line.

## Tests

The six groups above.

## Done when

- [ ] `uv run pytest tests/test_isolation.py` passes
- [ ] Every `/v1` route of the contract file is covered by point 2
- [ ] `uv run ruff check src tests` reports no problems

Later tickets that add a route (T-601, T-603 to T-607) must add it here. Their own "Done when" lists say so.

## Not in this ticket

- Checking the service token. T-305 does that
- Roles and admin rights. Release 1 has none
