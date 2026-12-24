# T-114 · Engine: list pass

| | |
| --- | --- |
| Milestone | 1 · Engine core |
| Stage | S1 |
| Depends on | T-112, T-109 |
| Requirements | RCP-2, RCP-3, RCP-5 |
| Design | SDD 7, 7.1 |
| Size | Large |
| Network | No |

## Goal

Follow a recipe through a site's job list, page by page, and return the jobs found plus the facts needed to judge the run.

## Files

- Create: `src/engine.py`, `tests/test_engine_list.py`

## Build

Define `ListedJob` and `ListResult` as in SDD section 7, and add one field to `ListResult`: `dropped: int = 0`.

```python
def list_pass(recipe: Recipe, fetcher: Fetcher, budget: RunBudget) -> ListResult: ...
def page_url_for(start_url: str, pagination: Pagination, page_index: int) -> str: ...
```

`page_url_for` (for `kind: param`): set the query parameter `pagination.param` to `start + page_index * step` on the start URL. Replace it if the URL already has it. Keep the other parameters and their order.

`list_pass`, for each start URL in order:

1. `fmt = recipe.listing.format`. The first URL is the start URL itself for `none` and `next_link`, and `page_url_for(start_url, pagination, 0)` for `param`.
2. Before each page: if `budget.exhausted()`, or `budget.pages_left()` is false, stop with `stopped_by="limit"`.
3. `fetcher.get(url, accept=fmt)`. On `FetchError`: stop with `stopped_by="error"` and copy `reason`, `status` and `detail` into the result. Keep the jobs found so far.
4. `budget.charge_page()`. Add 1 to `pages`.
5. `parse_document`. A `ValueError` is treated like a fetch error with reason `structure_changed`.
6. Check every anchor with `marker_present`. On the **first page of the first start URL**, a missing anchor sets `anchors_ok = False` and ends the whole pass with `stopped_by="error"`, `error_reason = structure_changed`. On a later page, a missing anchor ends the pass the same way but keeps the jobs found so far.
7. On the first page only: `site_count = read_count(...)` if the recipe has `count`; `empty_marker_seen = marker_present(...)` if it has `empty_marker`.
8. `select_items`. For each item, apply every listing field rule with `extract_value(item, rule, fmt, base_url=<page URL>, field=rule.name)`. Leave out empty values.
9. An item with no `title` or no `url` is dropped: add 1 to `dropped`.
10. An item whose `url` **and** `title` were both already seen in this pass is skipped silently. This removes a job that shows on two pages. Two different jobs that share one URL are both kept.
11. Otherwise append `ListedJob(fields=..., page_url=<page URL>)`.
12. Next page:
    - `none`: no next page.
    - `next_link`: `extract_value(doc, pagination.next, fmt, base_url, field="url")`. Stop when it is missing or was already visited.
    - `param`: stop when this page had no item at all, or no item that was new. Otherwise the next index.

`anchors_ok` starts as `True`. When every start URL ends normally, `stopped_by="end"`.

The engine never opens a connection itself and never touches the database. It imports nothing from `src/llm.py`.

## Tests

Use `fixture_fetcher` and `fixture_recipe` from `tests/fixture_sites.py`.

`simple_html`:
- Returns 5 jobs, `pages == 3`, `site_count == 5`, `anchors_ok`, `stopped_by == "end"`, `dropped == 0`.
- The first job has `title`, an absolute `url`, `location == "Munich"` and `posting_id == "101"`.
- The fetcher was asked for `?page=1`, `?page=2`, `?page=3`, in that order.
- With `limits.max_pages = 1`: 3 jobs and `stopped_by == "limit"`. `budget.exhausted()` is still `None` afterwards, so job pages can still be read.

`simple_json`:
- Returns 3 jobs with `description` as plain text, `site_count == 3`, `pages == 3` and `stopped_by == "end"`.

`empty_site`:
- Returns 0 jobs, `anchors_ok`, `empty_marker_seen`, `stopped_by == "end"`.

Changed copies of the fixture (build the page dict in the test):
- Page 1 without `table#results`: 0 jobs, `anchors_ok is False`, `error_reason == structure_changed`.
- Page 2 missing from the fetcher: 3 jobs, `stopped_by == "error"`, `error_reason == structure_changed`, `error_status == 404`.
- A row whose link has no text: `dropped == 1`.
- The same job listed on page 1 and page 2: it appears once.
- A `next_link` recipe over three linked pages reads all three and stops.
- A `next_link` that points back to page 1 stops and does not loop.

`page_url_for`:
- `("https://a.example.test/jobs", param=page, start=1, step=1, index=2)` gives `...?page=3`.
- A URL that already has `?q=x&page=1` keeps `q=x` and replaces `page`.

## Done when

- [x] `uv run pytest tests/test_engine_list.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] `src/engine.py` imports no HTTP library and no database module

## Not in this ticket

- Detail pages (T-115)
- Deciding the run's outcome (T-204)
- Vacancy keys (T-201)
