# T-113 · Structured job data

| | |
| --- | --- |
| Milestone | 1 · Engine core |
| Stage | S1 |
| Depends on | T-112, T-109 |
| Requirements | RCP-4 |
| Design | SDD 7.4 |
| Size | Small |
| Network | No |

## Goal

Read `JobPosting` data that a page carries in a JSON-LD block, and copy its values into vacancy fields.

## Files

- Create: `src/structured.py`, `tests/test_structured.py`

## Build

```python
def find_job_postings(page_html: str) -> list[dict]: ...
def fields_from_posting(posting: dict) -> dict[str, str]: ...
```

`find_job_postings`:
1. Parse the page with `lxml.html.fromstring`. A parse failure returns `[]`.
2. For every `<script type="application/ld+json">`, parse its text with `json.loads`. Skip a block that is not valid JSON. Skip a block larger than 500,000 characters.
3. Collect every object whose `@type` is `"JobPosting"`, or a list containing it. Look at the top level, inside a top-level list, and inside a top-level `@graph` list. Go no deeper.

Nothing in the page is executed. The script text is only read as data.

`fields_from_posting` copies values with this table. A missing or empty value is left out of the result.

| From | To | How |
| --- | --- | --- |
| `title` | `title` | `clean_text`, cut at 1,000 |
| `description` | `description` | `html_to_text` when `looks_like_html`, then `clean_text`, cut at 50,000 |
| `datePosted` | `posted_at` | `iso_date_or_none` |
| `validThrough` | `closes_at` | `iso_date_or_none` |
| `employmentType` | `employment_type` | A list is joined with `", "` |
| `hiringOrganization.name` | `company` | A plain string for `hiringOrganization` is used as is |
| `jobLocation` | `location` | See below |
| `identifier.value` | `posting_id` | A plain string or number for `identifier` is used as is |
| `jobLocationType` | `work_arrangement` | The raw value |

Location: `jobLocation` is an object or a list of objects. For each one, take `address.addressLocality`, `address.addressRegion` and `address.addressCountry` (a country object's `name`), and join the parts that exist with `", "`. Several locations are joined with `" | "`. An `address` that is a plain string is used as is.

Values are copied, never interpreted. `"TELECOMMUTE"` stays `"TELECOMMUTE"`.

## Tests

- A page with one `JobPosting` block returns one posting.
- A page with a block that is a list of two objects, one of them a `JobPosting`, returns one.
- A page with `{"@graph": [...]}` holding a `JobPosting` returns it.
- `@type: ["JobPosting", "Thing"]` counts.
- A block with broken JSON is skipped, and a valid block after it is still found.
- A page with no JSON-LD returns `[]`.
- `fields_from_posting` on a full posting returns all nine fields with the expected values.
- `employmentType: ["FULL_TIME", "PART_TIME"]` gives `"FULL_TIME, PART_TIME"`.
- Two locations give `"Munich, BY, DE | Berlin, DE"`.
- `datePosted: "last week"` leaves `posted_at` out.
- `description` with HTML tags comes back as plain text.
- An empty posting returns `{}`.
- The fixture page `simple_html` job 104 yields `employment_type == "PART_TIME"` and `closes_at == "2027-01-31"`.

## Done when

- [x] `uv run pytest tests/test_structured.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Microdata (`itemprop`) parsing. A recipe reads those with ordinary CSS selectors
- Merging structured data with recipe fields (T-115)
- Pay. `baseSalary` has too many shapes; a recipe field reads pay when a site shows it
