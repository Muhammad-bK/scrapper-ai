# E-05 · Safety check on real connections

| | |
| --- | --- |
| Milestone | E · Experiment |
| Stage | S0 |
| Depends on | T-108 |
| Requirements | SEC-2, SEC-3, SEC-4 |
| Design | SDD 6.3 |
| Size | Small |
| Network | **Yes.** Only `example.com`, the address reserved for examples |
| Owner needed | Yes, to start it. It makes at most 10 requests to `example.com` |

## Goal

Show on a real connection that the fetcher talks only to the address it checked. Unit tests use fakes. This one check uses the real network stack.

## Files

- Create: `tests/test_live_safety.py`, `docs/evidence/S0-safety.md`

## Build

Every test in this file is marked `@pytest.mark.live`. They are skipped unless someone runs `uv run pytest -m live`. They need `SCRAPER_CONTACT` to be set, and the `db` fixture.

Create one site with the URL `https://example.com/` and `allowed_hosts = ["example.com"]`.

| # | Test | Expect |
| --- | --- | --- |
| 1 | A normal `LiveFetcher.get("https://example.com/")` | Status 200, and the text contains "Example Domain" |
| 2 | The request went to a numeric address | Wrap `httpx.Client` to record the URL it was given: the host part is an IP address, the `Host` header is `example.com`, and `sni_hostname` is `example.com` |
| 3 | A new client per request | Two `get` calls create two clients |
| 4 | The certificate is checked against the host name | Call the pinned address with `sni_hostname` set to `wrong.example`: the connection fails |
| 5 | A resolver that returns `127.0.0.1` for `example.com` | `validation_failed`, and no client was created |
| 6 | A resolver that returns one public and one private address | `validation_failed`, and no client was created |
| 7 | `http://example.com/` (plain HTTP) | Works, with the `Host` header set |
| 8 | A very small `SCRAPER_MAX_RESPONSE_BYTES` (100) | `unsupported`, and reading stopped early |

Use at most 10 requests in the whole file. Wait the normal 2 seconds between them. Do not point these tests at any other host.

## Tests

The eight above.

## Done when

- [ ] `uv run pytest -m live tests/test_live_safety.py` passes on the owner's machine
- [ ] `uv run pytest` (without `-m live`) skips all eight
- [ ] The result is noted in `docs/evidence/S0-safety.md`: the date, the versions of Python and `httpx`, and "8 passed"

## Not in this ticket

- Any change in `src/`. If a test fails, stop and report it
- Testing against private or internal addresses on a real network
