# T-408 · Plain analysis

| | |
| --- | --- |
| Milestone | 4 · AI set-up |
| Stage | S2 |
| Depends on | T-405, T-406 |
| Requirements | SET-4 |
| Design | SDD 12.3 |
| Size | Medium |
| Network | No |

## Goal

Try to build a working recipe with no AI call at all. Many sites carry structured job data, and for those a recipe can be worked out by plain code for free.

## Files

- Create: `src/plain_setup.py`, `tests/test_plain_setup.py`, `recipes/platforms/README.md`, `data/fixtures/structured_site/` (hand-made)

## Build

```python
def link_selector(links: list[str]) -> str | None: ...
def structured_list_recipe(site_url: str, links: list[str]) -> Recipe | None: ...
def platform_recipe(site_url: str, platform: str | None) -> Recipe | None: ...
def run_plain_setup(site: dict, assessment: Assessment, page: FetchResult | None,
                    fetcher: Fetcher) -> tuple[Recipe, ValidationReport, list[tuple[str, str, str]]] | None: ...
```

### Strategy 1: structured list

Used when `assessment.job_links >= 1`.

`link_selector(links)`: take the path of every job-like link. Find the longest path prefix that ends in `/` and is shared by at least 80% of them, for example `/jobs/`. Return `a[href*="/jobs/"]`. Return `None` when the shared prefix is only `/`.

`structured_list_recipe` builds this recipe:

```yaml
schema_version: 1
start_urls: [<site_url>]
listing:
  format: html
  item: {css: '<the link selector>'}
  fields:
    - {name: title, css: ':self'}
    - {name: url, css: ':self', attr: href}
  pagination: {kind: none}
  anchors:
    - {css: '<the link selector>'}
detail:
  format: html
  fields: []
  structured_data: prefer
limits: {max_pages: 50, max_requests: 800, max_megabytes: 100, max_seconds: 1800}
notes: "Built by plain analysis: job links plus structured job data."
```

The recipe is useful only when the job pages carry `JobPosting` data. The checks decide that: without it, the `details` check fails.

### Strategy 2: platform template

`platform_recipe` looks for `recipes/platforms/<platform>.yaml`. If the file exists, it replaces `{site_url}` and `{host}` in the file's text and parses it with `parse_recipe`. If there is no platform or no file, it returns `None`.

No template file ships with this ticket. `recipes/platforms/README.md` explains the two placeholders in five lines. Templates are added later, one per ticket, from what the site census finds.

### `run_plain_setup`

`page` is the site's page that the assessment already fetched. Nothing is fetched twice for it.

1. The links for strategy 1 are `job_like_links(parse_document(page.text, "html"), page.url, site["allowed_hosts"])` from T-405. With no page, or with `assessment.job_links == 0`, strategy 1 is skipped.
2. Build the candidates, in order: strategy 2, then strategy 1. Skip a `None`.
3. For each candidate: `recording = RecordingFetcher(fetcher)`, then `report = validate_recipe(candidate, site, recording)`. A new `RecordingFetcher` for each candidate keeps the pages of one try apart from the next.
4. Return the first candidate whose report passed and is **not** unproven, as `(recipe, report, recording.pages)`. Those pages are exactly what the passing checks read: list pages first, then job pages.
5. Otherwise return `None`.

At most two candidates are tried. This module never calls the AI.

## Tests

- `link_selector(["/jobs/1", "/jobs/2", "/jobs/3"])` (as full URLs) gives `a[href*="/jobs/"]`.
- Links with no shared prefix give `None`.
- With 10 links where 9 share `/stellen/`, the selector uses `/stellen/`.
- `structured_list_recipe` returns a recipe that `parse_recipe` accepts.
- `platform_recipe` with an unknown platform returns `None`.
- `platform_recipe` with a template file in a temporary folder fills both placeholders. Pass the folder through a module-level constant that the test patches.
- `structured_site` fixture (a list of links to job pages that carry `JobPosting` blocks): `run_plain_setup` returns a recipe, a passing report with full descriptions, and the pages the checks read. No URL appears twice in those pages.
- `simple_html` fixture (links under `/job/`, and the first-page job pages carry no structured data): the candidate fails its `details` check, so `run_plain_setup` returns `None`.
- A site whose assessment has `job_links == 0` and no platform: returns `None`, and the fetcher was not called.

## Done when

- [ ] `uv run pytest tests/test_plain_setup.py` passes
- [ ] `uv run ruff check src tests` reports no problems
- [ ] `src/plain_setup.py` does not import `src.llm`

## Not in this ticket

- Templates for real platforms
- Pagination guessing. A site that needs it goes to the AI step
- Saving the recipe (T-412)
