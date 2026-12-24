# T-115 · Engine: detail pass

| | |
| --- | --- |
| Milestone | 1 · Engine core |
| Stage | S1 |
| Depends on | T-114, T-113 |
| Requirements | RCP-3, RCP-4 |
| Design | SDD 7.2, 7.4 |
| Size | Medium |
| Network | No |

## Goal

Read one job's own page and return its full set of fields.

## Files

- Change: `src/engine.py`
- Create: `tests/test_engine_detail.py`

## Build

Define `DetailResult` as in SDD section 7.

```python
def detail_pass(recipe: Recipe, job: ListedJob, fetcher: Fetcher, budget: RunBudget) -> DetailResult: ...
def detail_url(recipe: Recipe, job: ListedJob) -> str: ...
```

`detail_url`: `recipe.detail.url_template` with `{posting_id}` replaced by the job's URL-encoded `posting_id`, when the template is set. Otherwise the job's `url`.

`detail_pass`:

1. If `recipe.detail is None`: return `DetailResult(fields=job.fields, anchors_ok=True)`. No request is made.
2. If `budget.exhausted()`: return `DetailResult(fields=job.fields, anchors_ok=True, error_reason=Reason.LIMIT_REACHED)`.
3. `fetcher.get(detail_url(...), accept=recipe.detail.format)`. On `FetchError`, return the list fields with `anchors_ok=False` and the error's reason and detail.
4. `parse_document`. A `ValueError` gives `error_reason = structure_changed`.
5. Check the detail anchors. A missing one gives `anchors_ok=False` and `error_reason = structure_changed`, and the list fields are returned unchanged.
6. For each detail field rule:
   - `main_text: true`: the value is `main_text(<raw page text>)`, cut at 50,000 characters.
   - otherwise `extract_value(doc, rule, fmt, base_url=<final URL>, field=rule.name)`.
7. Structured data, only for `format: html` and when `structured_data` is not `off`: take the first posting from `find_job_postings(<raw page text>)` and run `fields_from_posting`.
   - `fallback`: a structured value is used only for a field the recipe rules left empty.
   - `prefer`: a structured value replaces the recipe rule's value.
8. Merge: start from the list fields, then lay the detail fields on top. A detail value that is empty never removes a list value.

## Tests

Use the fixtures from T-109. Get each `ListedJob` by running `list_pass` first.

`simple_html`:
- Job 101: `description` is at least 300 characters, `posted_at == "2026-12-01"`, and `title`, `location`, `posting_id` are kept from the list.
- Job 104 with `structured_data: fallback`: `employment_type == "PART_TIME"` and `closes_at == "2027-01-31"` come from the structured data. `description` comes from the recipe rule.
- Job 104 with `structured_data: off`: no `employment_type`.
- Job 104 with `structured_data: prefer` and a page whose structured title differs from the list title: the structured title wins.
- Job 105: `description` is present but shorter than 200 characters. The engine returns it as it is. Judging it is T-206's job.

`simple_json`:
- `detail` is missing, so the result equals the list fields and the fetcher was not called.

Other cases:
- A detail page missing from the fetcher: `anchors_ok is False`, `error_reason == structure_changed`, and the list fields are returned.
- A detail anchor that is not on the page: `anchors_ok is False`.
- An exhausted budget: `error_reason == limit_reached` and the fetcher was not called.
- A recipe with `detail.url_template: "https://careers.example.test/job/{posting_id}"`: the fetcher was asked for exactly that URL.
- A recipe with `description: {main_text: true}` on a page with a long article body: the description contains a sentence from that body.
- A detail rule that finds nothing does not remove the `location` read from the list.

## Done when

- [x] `uv run pytest tests/test_engine_list.py tests/test_engine_detail.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] `src/engine.py` is under 300 lines

## Not in this ticket

- Deciding whether a description is long enough (T-206)
- Choosing which jobs get a detail fetch (T-207)
