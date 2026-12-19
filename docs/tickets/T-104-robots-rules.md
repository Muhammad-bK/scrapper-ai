# T-104 · robots.txt rules

| | |
| --- | --- |
| Milestone | 1 · Engine core |
| Stage | S1 |
| Depends on | T-004 |
| Requirements | POL-1 |
| Design | SDD 6.5 |
| Size | Small |
| Network | No |

## Goal

Decide whether robots.txt allows a URL, and keep each host's robots.txt for 24 hours.

## Files

- Create: `src/robots.py`, `tests/test_robots.py`

## Build

```python
ROBOTS_AGENT = "JobScraper"

def robots_url(scheme: str, host: str) -> str: ...
def allowed(status: int | None, body: str, url: str) -> bool: ...
def load_cached(host: str, max_age_seconds: int = 86400) -> dict | None: ...
def save_cached(host: str, status: int, body: str) -> None: ...
```

- `robots_url("https", "a.example")` returns `https://a.example/robots.txt`.
- `allowed` is a pure function. `status` is the status of the robots.txt response, or `None` when it could not be fetched.

| `status` | Result |
| --- | --- |
| 200 | Parse `body` with `urllib.robotparser.RobotFileParser` (`parser.parse(body.splitlines())`) and return `parser.can_fetch(ROBOTS_AGENT, url)` |
| 404 or 410 | `True` |
| 401 or 403 | `False` |
| Anything else, or `None` | `False` |

- `load_cached` returns the `robots_cache` row for the host as a dict, or `None` if there is no row or it is older than `max_age_seconds`.
- `save_cached` inserts or replaces the row, with `fetched_at = now()`. It stores at most the first 500,000 characters of `body`.

This module does not fetch anything. The fetcher does that in T-107.

## Tests

`allowed`:
- Status 200, body `User-agent: *\nDisallow: /private/`: `/jobs` is allowed, `/private/x` is not.
- Status 200, a rule for `User-agent: JobScraper` that disallows `/`: nothing is allowed, even though `*` allows everything.
- Status 200 with an empty body: allowed.
- Status 404: allowed. Status 403: not allowed. Status 500: not allowed. `None`: not allowed.

Cache, with the `db` fixture:
- `load_cached` on an unknown host returns `None`.
- After `save_cached("a.example", 200, "x")`, `load_cached("a.example")` returns status 200 and body `x`.
- With `max_age_seconds=0` the same row is not returned.
- A second `save_cached` for the same host replaces the first.

## Done when

- [ ] `uv run pytest tests/test_robots.py` passes
- [ ] `uv run ruff check src tests` reports no problems
- [ ] The module imports no HTTP library

## Not in this ticket

- Fetching robots.txt (T-107)
- `Crawl-delay` handling. The scraper's own 2-second gap is stricter than most
