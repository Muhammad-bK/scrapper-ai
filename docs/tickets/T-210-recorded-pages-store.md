# T-210 · Recorded pages store

| | |
| --- | --- |
| Milestone | 2 · Collection and vacancies |
| Stage | S1 |
| Depends on | T-203, T-109, T-114 |
| Requirements | RCP-7, SEC-8 |
| Design | SDD 4.4 (`recorded_pages`), 17, 18 |
| Size | Medium |
| Network | No |

## Goal

Keep the pages a recipe was approved on, so any later engine change can be replayed against them.

## Files

- Create: `src/page_store.py`, `tests/test_page_store.py`

## Build

```python
class RecordingFetcher:
    """Wraps another fetcher and remembers every page it returned."""
    def __init__(self, inner: Fetcher): ...
    pages: list[tuple[str, str, str]]     # (url, content_type, body), in order
    budget: RunBudget | None              # a property: reads and sets the inner fetcher's budget
    def get(self, url: str, accept: Literal["html", "json"] = "html") -> FetchResult: ...

def url_hash(url: str) -> str: ...
def url_shown(url: str) -> str: ...
def scrub_page(body: str, content_type: str) -> str: ...
def save_recorded_pages(recipe_id: int, pages: list[tuple[str, str, str, str]]) -> int: ...
def replay_fetcher(recipe_id: int, budget: RunBudget | None = None) -> Fetcher: ...
```

- `RecordingFetcher.get` calls the inner fetcher, stores the page under the URL that was **asked for**, and returns the result unchanged. A `FetchError` passes through and stores nothing.
- `url_hash` is the SHA-256 hex digest of the URL exactly as asked for.
- `url_shown` is the URL without its query string and fragment.
- `scrub_page`, for HTML content types:
  1. Remove every `<script>` element except those with `type="application/ld+json"`.
  2. Remove comments.
  3. Empty the `value` of every `<input type="hidden">`.
  4. Remove `<meta>` elements whose `name` contains `csrf` or `token`.
  5. Cut the result at 1,000,000 characters.
  Links (`href`) are left exactly as they are. For other content types, only the cut applies.
- `save_recorded_pages` takes `(url, role, content_type, body)` tuples, where `role` is `list` or `detail`. It deletes the recipe's existing rows. A URL that appears twice in the list is stored once, and the first one wins (the table allows one row per recipe and URL). Then it stores at most 12 pages, each with `url_hash`, `url_shown` and the scrubbed body. It returns how many it stored.
- `replay_fetcher` returns a fetcher that answers from the recipe's rows, found by `url_hash`. An unknown URL raises `FetchError(Reason.STRUCTURE_CHANGED, "not recorded", status=404)`. It honours a budget the same way `RecordedFetcher` does.

## Tests

- `RecordingFetcher` over `fixture_fetcher("simple_html")`: after two `get` calls, `pages` holds both, in order. After a failing `get`, it still holds two.
- `url_hash` differs for `?page=1` and `?page=2`. `url_shown` is the same for both and contains no `?`.
- `scrub_page` on an HTML page: a normal `<script>` is gone; a JSON-LD script is kept; a comment is gone; a hidden input's value is empty; a `<meta name="csrf-token">` is gone; an `<a href="/jobs?page=2">` is unchanged.
- `scrub_page` on JSON returns the same text.
- A 2,000,000-character body is cut at 1,000,000.

With the `db` fixture, a site and a saved recipe:
- `save_recorded_pages` with 3 pages returns 3, and the rows hold no query string in `url_shown`.
- Saving again replaces the old rows.
- Saving 20 pages stores 12.
- Saving a list that holds the same URL twice stores it once and does not raise.
- Setting `budget` on a `RecordingFetcher` sets it on the inner fetcher.
- `replay_fetcher(recipe_id).get(<a saved URL>)` returns the scrubbed body. An unsaved URL raises `structure_changed`.
- Running `list_pass` with the `simple_html` recipe over a `replay_fetcher` built from recorded fixture pages returns the same 5 jobs as over the fixture itself.

## Done when

- [ ] `uv run pytest tests/test_page_store.py` passes
- [ ] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Deciding which pages to record (T-211)
- Replaying every approved recipe in one command (T-609)
- Committing recorded pages to git. Real pages are never committed
