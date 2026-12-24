# T-405 · Site assessment

| | |
| --- | --- |
| Milestone | 4 · AI set-up |
| Stage | S2 |
| Depends on | T-108, T-113, T-202, E-01 |
| Requirements | REG-3, REG-4 |
| Design | SDD 12.2 |
| Size | Medium |
| Network | No (the tests use fixtures) |

## Goal

Look at a new site once, with no AI, and decide whether the scraper can support it. If not, say why in plain words.

## Files

- Create: `src/assess.py`, `tests/test_assess.py`, `data/fixtures/assess/` (small hand-made pages)

## Build

```python
class Assessment(BaseModel):
    reachable: bool = False
    allowed: bool = True
    platform: str | None = None
    structured_data: bool = False
    sitemaps: list[str] = []
    job_links: int = 0
    sample_job_url: str | None = None
    needs_login: bool = False
    needs_browser: bool = False
    redirect_host: str | None = None
    supported: bool = False
    reason: str | None = None        # one plain sentence when not supported

def job_like_links(doc, base_url: str, allowed_hosts: list[str]) -> list[str]: ...
def assess_page(url: str, page: FetchResult | None, error: FetchError | None,
                allowed_hosts: list[str], robots_body: str = "") -> Assessment: ...
def assess_site(site_id: int, fetcher: Fetcher | None = None) -> tuple[Assessment, FetchResult | None]: ...
```

`assess_page` is pure. It makes no request.

**When the fetch failed** (`error` is set):

| Error | Result |
| --- | --- |
| `robots_disallowed` | `allowed = False`. Reason: "The site's robots.txt does not allow automated reading of this page." |
| `blocked` with status 401 | `needs_login = True`. Reason: "The page needs a login." |
| `blocked` with another status | Reason: "The site refuses automated readers." |
| `validation_failed` whose detail starts with `redirect to a host that is not allowed: ` | `redirect_host` is the host from the detail. Reason: "The page redirects to <host>. Approve that host and try again." |
| Anything else | Reason: "The page could not be read (<reason code>)." |

In all of these `supported` is false.

**When the fetch worked:**

1. `reachable = True`.
2. `platform = detect_platform(url, page.text)` from `src/platforms.py`.
3. `structured_data` is true when `find_job_postings(page.text)` from `src/structured.py` returns at least one block.
4. `sitemaps` is every `Sitemap:` line of `robots_body`, at most 5.
5. `job_like_links`: links on the page that are on an allowed host, whose path differs from the page's own path, and whose path matches this pattern, case ignored: `job|stelle|position|vacanc|opening|posting|requisition`. Unique, in page order. `job_links` is how many. `sample_job_url` is the first.
6. `needs_login`: the page has an `<input type="password">` and `job_links == 0`.
7. `needs_browser`: the visible text (`html_to_text`) is shorter than 200 characters, the page has at least one `<script>`, `job_links == 0` and `structured_data` is false. Not checked for JSON pages.
8. `supported = not needs_login and not needs_browser`. Reasons: "The page needs a login." and "The page shows its jobs only with a browser. Release 1 reads plain pages only."

**`assess_site`:**
1. Load the site. Build a `LiveFetcher` when none is given, with `Limits(max_pages=1, max_requests=7, max_megabytes=10, max_seconds=60)`. (Changed during implementation from `max_requests=2`: robots.txt and each redirect hop count as requests, so with 2 a redirect could never be reported, SDD 12.2.)
2. Fetch the site's URL once. Catch `FetchError`.
3. Read the cached robots.txt body for the host with `load_cached`.
4. `assess_page(...)`.
5. Store the assessment in `sites.assessment`.
6. When not supported and `redirect_host` is empty: `set_site_state(site_id, SiteState.UNSUPPORTED, reason)`.
7. When `redirect_host` is set: keep the state `registered` and store the reason in `state_reason`.
8. Return the assessment and the fetched page.

The assessment makes one page request. The fetcher makes the robots.txt request itself.

## Tests

`assess_page`, with hand-made pages:
- A list page with ten job links: supported, `job_links == 10`, `sample_job_url` is the first link.
- A page with a `JobPosting` block: `structured_data` is true.
- A login page with a password field: not supported, and the reason mentions a login.
- A page with only `<div id="root"></div>` and a script: `needs_browser`, and the reason mentions a browser.
- Each row of the error table gives the stated result.
- A robots body with two `Sitemap:` lines gives two sitemaps.
- Links to another host are not counted. A link to the page's own path with another query string (a "next page" link) is not counted.
- A JSON page is never marked as needing a browser.

`assess_site`, with the `db` fixture and a small stub fetcher: a class with `budget = None`, a `requested` list, and a `get` that returns a given `FetchResult` or raises a given `FetchError`. A `RecordedFetcher` cannot raise a redirect or a login error.
- A good site keeps state `registered` and gets an assessment with `supported: true`.
- A login page sets the site to `unsupported` with the reason in `state_reason`.
- A redirect to another host keeps `registered`, and `assessment.redirect_host` holds the host.
- The fetcher was asked for exactly one page.

## Done when

- [x] `uv run pytest tests/test_assess.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] `src/assess.py` does not import `src.llm`

## Not in this ticket

- Building a recipe (T-408)
- Fetching sitemap files. Only their addresses are recorded
- The task handler (T-412)
