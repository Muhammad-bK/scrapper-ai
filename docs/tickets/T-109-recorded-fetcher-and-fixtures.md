# T-109 · Recorded fetcher and fixture pages

| | |
| --- | --- |
| Milestone | 1 · Engine core |
| Stage | S1 |
| Depends on | T-106, T-102 |
| Requirements | RCP-7 |
| Design | SDD 6.1, 18 |
| Size | Medium |
| Network | No |

## Goal

Provide a fetcher that reads saved pages instead of the internet, and three small hand-made sites that every later test can use.

## Files

- Change: `src/fetch.py` (add `RecordedFetcher`)
- Create: `data/fixtures/simple_html/`, `data/fixtures/simple_json/`, `data/fixtures/empty_site/`, `tests/fixture_sites.py`, `tests/test_recorded_fetcher.py`

## Build

### `RecordedFetcher`

```python
class RecordedFetcher:
    def __init__(self, pages: dict[str, tuple[str, str]], budget: RunBudget | None = None): ...
    @classmethod
    def from_directory(cls, directory: Path, budget: RunBudget | None = None) -> "RecordedFetcher": ...
    requested: list[str]     # every URL asked for, in order
    def get(self, url: str, accept: Literal["html", "json"] = "html") -> FetchResult: ...
```

- `pages` maps a full URL to `(content_type, body)`.
- A known URL returns `FetchResult` with status 200. An unknown URL raises `FetchError(Reason.STRUCTURE_CHANGED, "not recorded", status=404)`.
- The budget is kept as the public attribute `budget`, so a run can hand its own budget to a fetcher that has none. When it is set: an exhausted budget raises `FetchError(Reason.LIMIT_REACHED, ...)` before anything else, and each `get` calls `budget.charge(len(body))`.
- `from_directory` reads `pages.json` in the directory: a list of `{"url": ..., "content_type": ..., "file": ...}`, with `file` relative to the directory.

### Fixture sites

All pages are written by hand for this project. Do **not** copy any page from a real website. Use the host `careers.example.test`.

Each folder holds `pages.json`, the page files, and a `recipe.yaml` that reads the site.

**`simple_html`**: an HTML list with pages and detail pages.

- List pages `https://careers.example.test/jobs?page=1`, `?page=2`, `?page=3`. Page 1 has jobs 101 to 103, page 2 has 104 and 105, page 3 has no job row.
- Every list page has `<table id="results">` and `<span class="total">5 jobs</span>`.
- A job row is `<tr class="job-row"><td><a class="job-link" href="/job/101">TITLE</a></td><td class="location">CITY</td></tr>`.

| Id | Title | Location | Detail page |
| --- | --- | --- | --- |
| 101 | Working Student Backend Development | Munich | Description of at least 300 characters |
| 102 | Senior Data Engineer | Berlin | Description of at least 300 characters |
| 103 | Working Student Marketing | Munich | Description of at least 300 characters |
| 104 | Research Assistant Machine Learning | Remote | Description of at least 300 characters, plus a `JobPosting` JSON-LD block with `employmentType: "PART_TIME"` and `validThrough: "2027-01-31"` |
| 105 | Office Manager | Hamburg | Description of only about 50 characters |

- A detail page is `https://careers.example.test/job/<id>` with `<h1>TITLE</h1>`, `<div class="job-description">…</div>` and `<meta itemprop="datePosted" content="2026-12-0N">` where N is the last digit of the id.
- `recipe.yaml`: `listing.format: html`, `item: tr.job-row`, fields `title`, `url`, `location`, `posting_id` (regex `/job/(\d+)`), `pagination: {kind: param, param: page, start: 1, step: 1}`, `count` from `span.total` with regex `(\d+)`, anchor `table#results`. Detail fields `description` and `posted_at`, `structured_data: fallback`.

**`simple_json`**: a JSON list with no detail pages.

- `https://api.example.test/jobs?offset=0` returns `{"total": 3, "jobs": [ ...2 jobs... ]}`, `?offset=2` returns 1 job, `?offset=4` returns an empty `jobs` list.
- A job is `{"id": "j1", "title": ..., "city": ..., "link": "https://careers.example.test/j/j1", "text": "<p>…at least 300 characters…</p>"}`.
- `recipe.yaml`: `listing.format: json`, `item: {path: "$.jobs[*]"}`, fields `title`, `url` (from `$.link`), `location` (from `$.city`), `posting_id` (from `$.id`), `description` (from `$.text`), `pagination: {kind: param, param: offset, start: 0, step: 2}`, `count: {path: "$.total"}`, anchor `{path: "$.total"}`. No `detail`. The anchor is `$.total` and not `$.jobs`, because the last page has an empty `jobs` list, and an empty list does not count as present.

**`empty_site`**: a site with no jobs today.

- `https://careers.example.test/empty` has `<div id="careers">` and the text `No open positions right now`, and no job row.
- `recipe.yaml`: item `div#careers li.opening`, fields `title` and `url`, `description` read on the detail page, anchor `div#careers`, `empty_marker: {text: "No open positions right now"}`.

### `tests/fixture_sites.py`

```python
FIXTURES = Path(__file__).resolve().parent.parent / "data" / "fixtures"
def fixture_fetcher(name: str, budget: RunBudget | None = None) -> RecordedFetcher: ...
def fixture_recipe(name: str) -> Recipe: ...
```

## Tests

- Each of the three `recipe.yaml` files loads with `load_recipe_file`.
- `fixture_fetcher("simple_html").get(".../jobs?page=1")` returns HTML containing `job-row`.
- An unknown URL raises `structure_changed` with status 404.
- `requested` lists the URLs in the order they were asked for.
- With a budget of `max_requests=1`, the second `get` raises `limit_reached`.
- Every URL in every `pages.json` uses a host ending in `.example.test`.

## Done when

- [ ] `uv run pytest tests/test_recorded_fetcher.py` passes
- [ ] `uv run ruff check src tests` reports no problems
- [ ] The three fixture folders exist with the content described above

## Not in this ticket

- Saving real pages into the database (T-210)
- Running a recipe against the fixtures (T-114, T-115)
