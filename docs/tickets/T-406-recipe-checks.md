# T-406 · Recipe checks

| | |
| --- | --- |
| Milestone | 4 · AI set-up |
| Stage | S2 |
| Depends on | T-115, T-109 |
| Requirements | SET-6, RCP-5, COL-4 |
| Design | SDD 12.5 |
| Size | Large |
| Network | No |

## Goal

Decide with plain code whether a recipe really works on its site. Every recipe from plain analysis or from the AI must pass these checks before a user sees it.

## Files

- Create: `src/validate.py`, `tests/test_validate.py`, `data/fixtures/checks/` (small hand-made variants)

## Build

```python
class Check(BaseModel):
    name: str
    passed: bool
    detail: str          # one plain sentence

class ValidationReport(BaseModel):
    passed: bool
    unproven: bool
    checks: list[Check]
    sample: list[dict[str, str]]     # up to 10 jobs, descriptions cut at 500 characters
    jobs_on_first_page: int
    site_count: int | None
    dropped: int                     # items with no title or no URL
    full_descriptions: int           # sampled jobs whose description is long enough
    list_pages: int                  # list pages that were read

def validate_recipe(recipe: Recipe, site: dict, fetcher: Fetcher) -> ValidationReport: ...
def failed_checks_text(report: ValidationReport) -> str: ...
```

`validate_recipe`:

1. Make a copy of the recipe with `Limits(max_pages=2, max_requests=8, max_megabytes=20, max_seconds=120)`. Build a `RunBudget` from it.
2. `listing = list_pass(copy, fetcher, budget)`. Stopping at the page limit is expected here and is not a failure. The fetcher that was passed in keeps its own, larger budget. This one only limits the list pages.
3. Run `detail_pass` for the first 5 jobs.
4. Build the checks below. `passed` is true when every check passed.
5. `sample` is the first 10 jobs: merged fields for the first 5, list fields for the rest.

| Check | Passes when | Skipped when |
| --- | --- | --- |
| `hosts` | Every start URL and every job URL is on a host in `site["allowed_hosts"]` | — |
| `list_page` | The first list page could be read. On failure the detail names the reason code | — |
| `anchors` | `listing.anchors_ok` is true | The list page could not be read |
| `items` | At least one job was found, or `listing.empty_marker_seen` is true | The list page could not be read |
| `list_fields` | `dropped <= 10%` of all items, and at least 90% of the job URLs differ | No jobs |
| `titles` | No title is longer than 200 characters. With 3 or more jobs, at least 2 titles differ | No jobs |
| `count` | The recipe has no `count`, or `listing.site_count` is a number that is at least the number of jobs found on page one | No jobs |
| `pagination` | `site_count` is unknown or not larger than the jobs on page one; or a second page was read and brought at least one new job | No jobs |
| `details` | Of the sampled jobs, at least 80% have a description of `scraper_min_description_chars` or more | No jobs |

A skipped check is recorded as passed, with the detail `skipped: <why>`.

"Jobs on page one" are the jobs whose `page_url` equals the `page_url` of the first job, which is the first page that was fetched. Do not compare with the start URL: with `param` pagination the first page's URL already carries the page parameter.

**Unproven.** When no job was found, `anchors` passed and the empty marker was seen: `passed = True` and `unproven = True`. A recipe with no `empty_marker` that finds no job fails the `items` check.

`failed_checks_text` returns one line per failed check, `- <name>: <detail>`, at most 1,500 characters. The AI loop puts this text into its next prompt.

Every `detail` sentence is written by this module. It never contains text taken from a page, except a reason code or a number.

## Tests

With fixtures. `site = {"allowed_hosts": ["careers.example.test"]}`.

- `simple_html`: passes, not unproven, 9 checks, a sample of 5 jobs, `site_count == 5`, `jobs_on_first_page == 3`, `list_pages == 2`, `full_descriptions == 4`.
- The fetcher was asked for at most 2 list pages and 5 detail pages.
- `empty_site`: passes with `unproven = True`.
- `empty_site` with the `empty_marker` removed from the recipe: fails `items`.
- An anchor that is not on the page: fails `anchors`.
- An `item` selector that matches nothing, on a page with jobs: fails `items`.
- A title selector that matches the whole row (titles longer than 200 characters): fails `titles`.
- A title selector that reads the same text on every row: fails `titles`.
- A URL selector that reads the same link on every row: fails `list_fields`.
- A count selector that reads `2` when page one has 3 jobs: fails `count`.
- A recipe with `pagination: none` on a site whose count is 5 and page one has 3: fails `pagination`.
- A description selector that matches a short teaser on every job page: fails `details`.
- A start URL on another host: fails `hosts`, and no request is made.
- A list page that answers 404: fails `list_page`, and the other checks are skipped.
- `failed_checks_text` of a report with two failures has two lines.
- No check detail contains text from the fixture pages.

## Done when

- [ ] `uv run pytest tests/test_validate.py` passes
- [ ] `uv run ruff check src tests` reports no problems
- [ ] `src/validate.py` does not import `src.llm` or `src.db`

## Not in this ticket

- The continuity check for repairs (T-602)
- Storing the report (T-407)
