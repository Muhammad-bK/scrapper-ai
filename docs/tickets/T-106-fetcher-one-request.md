# T-106 · Safe fetcher: one request

| | |
| --- | --- |
| Milestone | 1 · Engine core |
| Stage | S1 |
| Depends on | T-103, T-105, T-005, T-006 |
| Requirements | SEC-2, SEC-3, SEC-4, POL-3 |
| Design | SDD 6.1, 6.2 (steps 2, 3, 4, 8, 9, 10, 12), 6.3, 6.4 |
| Size | Large |
| Network | No. Tests use a fake transport and a fake resolver |

## Goal

Build the one door to the internet: a `get` that connects only to a checked public address, reads a capped amount, and reports problems with a fixed reason.

## Files

- Create: `src/fetch.py`, `tests/test_fetch_one.py`

## Build

Define `FetchResult`, `FetchError`, the `Fetcher` protocol and `LiveFetcher` as in SDD 6.1. Import `RunBudget` from `src/budget_run.py`.

`FetchError.__init__(self, reason: Reason, detail: str, status: int | None = None)` stores `scrub(detail, 300)`.

`LiveFetcher.get(url, accept="html")` does these steps. Later tickets add the others.

1. If `budget.exhausted()` is not `None`: raise `FetchError(Reason.LIMIT_REACHED, <limit name>)`.
2. `parse_target(url)`. A `ValueError` becomes `FetchError(Reason.VALIDATION_FAILED, ...)`.
3. `host_allowed(target.host, allowed_hosts)` must be true, else `FetchError(Reason.VALIDATION_FAILED, "host not allowed")`.
4. If `settings.scraper_contact` is empty: `FetchError(Reason.VALIDATION_FAILED, "SCRAPER_CONTACT is not set")`.
5. `ip = resolve_public(target.host, target.port, resolver)`. A `ValueError` becomes `FetchError(Reason.VALIDATION_FAILED, ...)`.
6. Open a **new** `httpx.Client` for this request: `follow_redirects=False`, `transport=transport` when one was given, timeouts from the settings (`connect` and `read`), `trust_env=False`.
7. Send `GET pinned_url(target, ip)` as a stream, with:
   - header `Host: <target.host>`
   - header `User-Agent: JobScraper/0.1 (+<scraper_contact>)`
   - header `Accept`: `text/html,application/xhtml+xml;q=0.9,*/*;q=0.1` for `html`, `application/json` for `json`
   - `extensions={"sni_hostname": target.host}` when the scheme is `https`
   - no cookies and no other headers
8. Read the body in chunks. Stop and raise `FetchError(Reason.UNSUPPORTED, "response too large")` once more than `scraper_max_response_bytes` were read. Also stop with `FetchError(Reason.TIMED_OUT, ...)` if reading takes more than 60 seconds in total (use `clock`).
9. `httpx.TimeoutException` and `httpx.TransportError` become `FetchError(Reason.TIMED_OUT, ...)`.
10. Call `budget.charge(bytes_read)` for every request that got a response, whatever the status.
11. A redirect status (301, 302, 303, 307, 308) raises `FetchError(Reason.VALIDATION_FAILED, "redirects are not followed yet")`. T-107 replaces this.
12. Map the status with the table in SDD 6.4. Pass the status into `FetchError`.
13. The content type is the `Content-Type` header, lower case, without parameters. If it is not allowed (SDD 6.4): `FetchError(Reason.UNSUPPORTED, "content type")`.
14. Decode the bytes with the response's charset, or UTF-8, using `errors="replace"`. Return `FetchResult` with `url` set to the URL that was asked for.

The budget is kept as the public attribute `budget`.

Only `GET` is ever sent. The class has no method for any other verb.

## Tests

Use `httpx.MockTransport` and a fake resolver that returns `93.184.216.34`.

- A 200 `text/html` response returns its text. The fake transport saw: URL host `93.184.216.34`, header `Host` equal to the real host, a `User-Agent` containing the contact, extension `sni_hostname` equal to the real host, method `GET`.
- A host that is not in `allowed_hosts` raises `validation_failed`, and the transport was never called.
- A resolver that returns `10.0.0.5` raises `validation_failed`, and the transport was never called.
- `http://127.0.0.1/` raises `validation_failed`.
- A missing contact raises `validation_failed`.
- A body larger than the cap raises `unsupported`. Use a small cap in the test settings.
- A body that is an endless generator stops at the cap.
- `application/octet-stream` raises `unsupported`. `application/ld+json` is accepted.
- Status mapping, one test each: 401 `blocked` with `status == 401`, 403 `blocked`, 404 `structure_changed`, 429 `rate_limited`, 503 `site_error`, 418 `unsupported`.
- A 302 raises `validation_failed`.
- A transport that raises `httpx.ConnectTimeout` gives `timed_out`.
- With an exhausted budget, `get` raises `limit_reached` and the transport was never called.
- After one successful `get`, `budget.requests == 1`.
- A `FetchError` built with a detail that holds `?token=abc` does not contain `abc`.

## Done when

- [ ] `uv run pytest tests/test_fetch_one.py` passes
- [ ] `uv run ruff check src tests` reports no problems
- [ ] `httpx` is imported in `src/fetch.py` and in no other file under `src/`

## Not in this ticket

- Redirects and robots.txt (T-107)
- Pacing, the daily cap and the stop switches (T-108)
- Retries (T-501)
- Cookies, sessions, proxies, POST, or any header beyond the three listed. They are not allowed in this project
