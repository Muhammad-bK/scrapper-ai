# T-108 · Safe fetcher: pacing, daily cap and stop switches

| | |
| --- | --- |
| Milestone | 1 · Engine core |
| Stage | S1 |
| Depends on | T-107 |
| Requirements | POL-2, SEC-9 |
| Design | SDD 6.2 (steps 1, 6, 7, 13) |
| Size | Medium |
| Network | No |

## Goal

Keep the scraper polite and stoppable: at most one request every two seconds, at most 2,000 a day per site, and an immediate stop when a switch is on.

## Files

- Change: `src/fetch.py`
- Create: `tests/test_fetch_pacing.py`

## Build

Add three constructor arguments to `LiveFetcher`. Each has a database-backed default defined in `src/fetch.py`.

| Argument | Shape | Default |
| --- | --- | --- |
| `stop_check` | `Callable[[], bool]` | Returns true when `sites.stopped` is true for `site_id`, or `service_state.stop_all` is `true` |
| `counter` | Object with `count_today() -> int` and `add_one() -> None` | Reads and upserts `fetch_counters` for `(site_id, current_date)` |
| `sleep`, `clock` | Already there from T-106 | `time.sleep`, `time.monotonic` |

Before every request, including robots.txt requests and each redirect hop, in this order:

1. `stop_check()` is true: raise `FetchError(Reason.KILL_SWITCH, "collection is stopped")`.
2. `counter.count_today() >= scraper_daily_request_cap`: raise `FetchError(Reason.RATE_LIMITED, "daily request cap reached")`.
3. If this fetcher made a request before, wait until `scraper_min_interval_seconds` have passed since that request **started**. Use `sleep` and `clock`.

After every request that was actually sent, whatever the result: `counter.add_one()`.

The default `counter.add_one()` runs:

```sql
INSERT INTO fetch_counters (site_id, day, requests) VALUES (%s, current_date, 1)
ON CONFLICT (site_id, day) DO UPDATE SET requests = fetch_counters.requests + 1
```

The fetcher sends `GET` only. Add a test that proves it (see below). This is the code-level proof for SEC-9.

## Tests

Use fakes for `stop_check`, `counter`, `sleep` and `clock`.

- With `stop_check` returning true, `get` raises `kill_switch` and the transport was never called.
- With the counter at the cap, `get` raises `rate_limited` and the transport was never called.
- Two `get` calls 0.5 seconds apart (fake clock) cause one `sleep(1.5)`.
- Two `get` calls 3 seconds apart cause no sleep.
- A `get` that needs robots.txt first sleeps between the robots.txt request and the page request.
- After a `get` with one redirect and a fresh robots.txt, the counter was increased 3 times.
- A request that fails with a timeout still increases the counter.
- Across every test in this file and in the two earlier fetch test files, the fake transport only ever sees method `GET`. Put the assertion in a shared helper.

With the `db` fixture:
- The default `counter` returns 0, then 1 after `add_one()`, for a site created in the test.
- The default `stop_check` is false; true after `UPDATE sites SET stopped = true`; true after setting `stop_all` to `true`.

## Done when

- [ ] `uv run pytest tests/test_fetch_one.py tests/test_fetch_redirects_robots.py tests/test_fetch_pacing.py` passes
- [ ] `uv run ruff check src tests` reports no problems
- [ ] `src/fetch.py` is under 350 lines. If not, move the database-backed defaults to `src/fetch_state.py`

## Not in this ticket

- Retries and `Retry-After` (T-501)
- The API calls that flip the switches (T-508)
