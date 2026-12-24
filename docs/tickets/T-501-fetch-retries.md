# T-501 · Retries in the fetcher

| | |
| --- | --- |
| Milestone | 5 · Schedule and life cycle |
| Stage | R1 |
| Depends on | T-108 |
| Requirements | COL-8, POL-2 |
| Design | SDD 6.6 |
| Size | Medium |
| Network | No |

## Goal

Try again, politely, when a site has a passing problem. A short hiccup should not fail a whole run.

## Files

- Change: `src/fetch.py`
- Create: `tests/test_fetch_retries.py`

## Build

Inside `LiveFetcher.get`, wrap the steps that send one request (steps 6 to 12 of SDD 6.2) in a retry loop.

- Retry only these reasons: `timed_out`, `site_error`, `rate_limited` (status 429).
- At most 3 retries after the first try. Wait 2, then 8, then 30 seconds before them. Use the injected `sleep`.
- **`Retry-After`.** When a 429 or a 503 answer has a `Retry-After` header:
  - a number of seconds, or an HTTP date, is read into seconds,
  - up to 120 seconds: wait that long instead of the normal wait,
  - more than 120 seconds, or a value that cannot be read as either: do not retry. Raise `FetchError(Reason.RATE_LIMITED, "the site asked for a long wait")`.
- Every try counts as one request: against the daily cap, against the run budget, and for the 2-second spacing.
- Before each retry, check the stop switches and the run budget again. If either says stop, raise that error instead.
- When the last try fails, raise its `FetchError`.
- Reasons that are never retried: `blocked`, `robots_disallowed`, `structure_changed`, `validation_failed`, `unsupported`, `limit_reached`, `kill_switch`.
- The robots.txt request is not retried.

To pass the header along, add `retry_after: float | None = None` to `FetchError`.

## Tests

With a fake transport, a fake resolver, a fake `sleep` that records its arguments, and the `db` fixture.

- 500, 500, 200: success after two retries. The recorded waits include 2 and 8.
- 500 four times: `site_error` is raised, and exactly 4 requests were made.
- A timeout, then 200: success.
- 429 with `Retry-After: 5`, then 200: the wait was 5 seconds.
- 429 with `Retry-After: 300`: `rate_limited` at once, and 1 request was made.
- 503 with a `Retry-After` HTTP date 10 seconds ahead: a wait of about 10 seconds. Inject the clock.
- `Retry-After: soon`: `rate_limited` at once.
- 404 is not retried: 1 request.
- 403 is not retried: 1 request.
- A redirect to a host that is not allowed is not retried.
- Each try added 1 to the daily counter and to the run budget.
- With the budget exhausted after the first try, the second try raises `limit_reached`.
- With the site stopped during the wait, the next try raises `kill_switch`.
- The T-106, T-107 and T-108 tests still pass.

## Done when

- [x] `uv run pytest tests/test_fetch_retries.py tests/test_fetch_one.py tests/test_fetch_redirects_robots.py tests/test_fetch_pacing.py` passes
- [x] `uv run pytest tests/test_hostile.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Retrying a whole run (T-503)
- Proxies, changing the user agent, or any way around a block. A block is reported, never worked around
