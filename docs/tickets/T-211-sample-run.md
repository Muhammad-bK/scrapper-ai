# T-211 · Sample run

| | |
| --- | --- |
| Milestone | 2 · Collection and vacancies |
| Stage | S1 |
| Depends on | T-115, T-203, T-204, T-210 |
| Requirements | SET-2 |
| Design | SDD 12.9 |
| Size | Medium |
| Network | No |

## Goal

Try a proposed recipe on a small part of its site and store what it found, so a person can look at real jobs before approving it.

## Files

- Create: `src/sample.py`, `tests/test_sample.py`

## Build

```python
SAMPLE_JOBS = 10

def sample_recipe(site_id: int, version: int, fetcher: Fetcher | None = None) -> dict: ...
```

1. Load the site and the recipe version. A missing one raises `ValueError`. A recipe that is not `proposed` raises `ValueError("recipe is not waiting for a decision")`.
2. `run_id = start_run(site_id, recipe_id, RunKind.SAMPLE)`.
3. Make a copy of the recipe with `limits` set to `max_pages=1`, `max_requests=15`, `max_megabytes=20`, `max_seconds=120`. Build `RunBudget` from it.
4. The inner fetcher is `fetcher`, or `LiveFetcher(site_id, site["allowed_hosts"], budget)` when none was given. If a fetcher was passed in and its `budget` attribute is `None`, set `fetcher.budget = budget`, so the run and the fetcher count on the same budget. Then `recording = RecordingFetcher(inner)`.
5. `listing = list_pass(copy, recording, budget)`.
6. For the first `SAMPLE_JOBS` jobs, run `detail_pass`.
7. Build the sample:

```python
{
    "jobs": [ {field: value, ...}, ... ],       # merged fields; description cut at 500 characters
    "summary": {
        "jobs_on_first_page": int,
        "dropped": int,
        "site_count": int | None,
        "anchors_ok": bool,
        "empty_marker_seen": bool,
        "full_descriptions": int,                # sampled jobs with >= scraper_min_description_chars
        "problems": [str, ...],                  # plain sentences, see below
    },
}
```

8. `problems` gets one plain sentence for each of these that is true:
   - The list page could not be read. Include the reason.
   - An anchor is missing.
   - No job was found and the empty-page marker is not on the page.
   - Some items had no title or no URL. Include how many.
   - Some sampled jobs have no full description. Include how many.
9. `store_sample(recipe_id, sample)`.
10. `save_recorded_pages(recipe_id, ...)`: the list page with role `list`, the detail pages with role `detail`.
11. `finish_run` with `decide_outcome(...)` and the counts from the budget. A sample reads one list page on purpose, so the page limit is a normal end here, and the site's count cannot be compared. When `listing.stopped_by == "limit"` and `budget.exhausted()` is `None`, pass `listing.model_copy(update={"stopped_by": "end", "site_count": None})`. Otherwise pass the listing as it is. Always pass `previous_complete_seen=None` and `details_left=0`. The sample's `summary` keeps the real `site_count`.
12. Return the sample.

A sample run never writes to `vacancies`.

## Tests

With the `db` fixture and the fixtures from T-109. Save each fixture recipe with `save_recipe` first.

`simple_html`:
- The sample has 3 jobs (page one only), `jobs_on_first_page == 3`, `site_count == 5`, `anchors_ok` true, `full_descriptions == 3`, and no problems.
- Every description in the sample is at most 500 characters.
- The fetcher was asked for 1 list page and 3 detail pages.
- `recorded_pages` holds 4 rows for this recipe: 1 `list`, 3 `detail`.
- A `sample` run row exists with outcome `results`. The `vacancies` table is still empty.
- `get_recipe` returns the stored sample.

`empty_site`:
- 0 jobs, `empty_marker_seen` true, and no problems.

Problems:
- A list page without its anchor: `problems` has a sentence about the missing anchor.
- An unknown start URL: `problems` has a sentence that the list page could not be read.
- A page where one row has no link text: a sentence with the number 1.

Guards:
- Sampling an `active` recipe raises `ValueError`.
- Sampling version 99 raises `ValueError`.

## Done when

- [ ] `uv run pytest tests/test_sample.py` passes
- [ ] `uv run ruff check src tests` reports no problems

## Not in this ticket

- The full recipe checks with pass and fail (T-406, wired in by T-407)
- The approve and reject decision (T-203, T-301)
