# T-107 · Safe fetcher: redirects and robots.txt

| | |
| --- | --- |
| Milestone | 1 · Engine core |
| Stage | S1 |
| Depends on | T-106, T-104 |
| Requirements | SEC-3, POL-1 |
| Design | SDD 6.2 (steps 5, 11), 6.5 |
| Size | Medium |
| Network | No |

## Goal

Follow redirects safely, re-checking every hop, and obey robots.txt before every request.

## Files

- Change: `src/fetch.py`
- Create: `tests/test_fetch_redirects_robots.py`

## Build

### Refactor first

Move steps 2 to 10 of T-106, and the decoding from step 14, into a private method `_request_once(url, accept) -> tuple[int, dict, str, int]`. It returns status, headers, text and bytes read. It raises nothing for any status: only for a refused URL, a time-out, a connection error or a body that is too large. `get` calls it, and then does steps 12 and 13 (the status table and the content type) on what it returned. All tests from T-106 must still pass.

### Redirects

In `get`, when `_request_once` returns 301, 302, 303, 307 or 308:

1. Read the `Location` header. Missing: `FetchError(Reason.VALIDATION_FAILED, "redirect without location")`.
2. Resolve it against the current URL with `urllib.parse.urljoin`.
3. Start again with the new URL. Every check runs again: scheme, host allowed, robots.txt, address.
4. After `scraper_max_redirects` hops: `FetchError(Reason.VALIDATION_FAILED, "too many redirects")`.
5. A redirect to a host that is not allowed raises `FetchError(Reason.VALIDATION_FAILED, "redirect to a host that is not allowed: <host>")`. Keep the host name in the detail. The assessment in T-405 reads it.

`FetchResult.url` is the final URL.

### robots.txt

Add a constructor argument `robots_cache`, an object with `load(host) -> dict | None` and `save(host, status, body) -> None`. The default uses `load_cached` and `save_cached` from `src/robots.py`.

Before each request (and each redirect hop), for the target host:

1. `row = robots_cache.load(host)`.
2. If there is none: fetch `robots_url(scheme, host)` with `_request_once`. Use the status it returns as it is: a 404 is recorded as 404, and the status table and the content-type check are not applied to robots.txt. A time-out or a too-large or compressed answer means nothing on that site is allowed **for this run** (SDD 6.5): keep it in the fetcher's memory and do not save it. Other `FetchError`s (a refused address, a missing contact, the budget) are raised as they are. For a real HTTP answer, call `robots_cache.save` with the status and the text. (Changed during implementation: the first version saved a time-out for 24 hours, which disagreed with SDD 6.5. See ASSUMPTIONS.) Redirects of robots.txt itself are not followed: treat a redirect status as "anything else".
3. If `allowed(status, body, url)` is false: raise `FetchError(Reason.ROBOTS_DISALLOWED, "robots.txt does not allow this path")`.

Within one `LiveFetcher` object, keep the row in memory after the first load, so robots.txt is looked up once per host per run.

The robots.txt request itself is not checked against robots.txt.

## Tests

Use `httpx.MockTransport`, a fake resolver, and an in-memory fake `robots_cache`.

Redirects:
- A 301 to another path on the same host returns the final page, and `FetchResult.url` is the final URL.
- A 302 to a host that is not allowed raises `validation_failed`, and the detail names that host.
- A redirect to `http://169.254.169.254/` raises `validation_failed`.
- A redirect to an allowed host that resolves to a private address raises `validation_failed`.
- A loop of redirects stops after 5 hops with `validation_failed`.
- A relative `Location: /jobs2` is resolved correctly.

robots.txt:
- With `Disallow: /jobs`, `get(".../jobs")` raises `robots_disallowed`, and the page itself was never requested.
- With robots.txt answering 404, the page is fetched.
- With robots.txt answering 403, the page is refused.
- With robots.txt timing out, the page is refused.
- Two `get` calls on one fetcher request robots.txt once.
- A cached row is used, and no robots.txt request is made.
- A redirect to a path that robots.txt disallows is refused.

## Done when

- [x] `uv run pytest tests/test_fetch_one.py tests/test_fetch_redirects_robots.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Pacing and the daily cap (T-108). robots.txt requests will be paced there too
- Retries (T-501)
