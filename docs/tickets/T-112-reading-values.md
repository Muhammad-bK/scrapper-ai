# T-112 · Reading values from a page

| | |
| --- | --- |
| Milestone | 1 · Engine core |
| Stage | S1 |
| Depends on | T-101, T-110, T-111 |
| Requirements | RCP-3 |
| Design | SDD 5.4, 7.3 |
| Size | Medium |
| Network | No |

## Goal

Apply one recipe rule to one piece of a page and get one clean value back.

## Files

- Create: `src/extract.py`, `tests/test_extract.py`

## Build

```python
def parse_document(text: str, fmt: Literal["html", "json"]) -> Any: ...
def select_items(doc: Any, item: Extractor, fmt: str) -> list[Any]: ...
def extract_value(node: Any, rule: Extractor, fmt: str, base_url: str,
                  field: str | None = None) -> str | None: ...
def marker_present(doc: Any, raw_text: str, marker: Marker, fmt: str) -> bool: ...
def iso_date_or_none(value: str) -> str | None: ...
def read_count(doc: Any, rule: Extractor, fmt: str) -> int | None: ...
```

- `parse_document`: `html` uses `lxml.html.fromstring`; `json` uses `json.loads`. Empty or unparseable text raises `ValueError`.
- `select_items`: HTML uses `doc.cssselect(item.css)`; JSON uses `find(doc, item.path)`.
- `marker_present`: `css` is true when the selector matches at least one element. `path` is true when `find` returns at least one value that is not `None`, `""`, `[]` or `{}`. `text` is true when the text appears in `raw_text`, ignoring case.
- `read_count`: read the value with `extract_value`, keep only its digits, and return them as an `int`. No digits returns `None`.

`extract_value` runs these steps in order. If any step yields nothing, return `None`.

1. **Select.**
   - HTML: the selector `:self` means `node` itself. Otherwise take the first element matched by `node.cssselect(rule.css)`.
   - JSON: take the first result of `find(node, rule.path)`. A string stays. A number or boolean becomes its string. A list or object yields nothing.
   - `rule.main_text` raises `ValueError("main_text is handled by the detail pass")`.
2. **Read** (HTML only). With `attr`: the attribute's value. When `attr` is `href` or `src`, make it absolute at once with `urljoin(base_url, value)`, so a later `regex` sees the full URL. Without `attr`: for `field == "description"` use `html_to_text` on the element's HTML; otherwise the element's text content.
3. For `field == "description"` in JSON: if `looks_like_html(value)`, pass it through `html_to_text`.
4. **`regex`.** Run `regex.search(rule.regex, value, timeout=0.1)` from the `regex` library. Keep group 1 if the pattern has a group, else the whole match. No match, or a `TimeoutError`, yields nothing.
5. **`template`.** Replace `{value}` with the value, URL-encoded with `urllib.parse.quote(value, safe="")`.
6. **URL.** If `field == "url"`: resolve against `base_url` with `urljoin`. This covers JSON values and `template` results. Other fields are left alone here, so a `posting_id` cut out of a link by `regex` stays `101` and does not become a URL.
7. **Dates.** If `field` is `posted_at`, `updated_at` or `closes_at`: with `date_format`, parse with `datetime.strptime` and return an ISO date, or an ISO date-time when the format contains `%H`. Without it, return `iso_date_or_none(value)`.
8. **Clean.** `clean_text(value, max_chars)`, with `max_chars` 50,000 for `description` and 1,000 for every other field. An empty result yields nothing.

`iso_date_or_none` returns the value when `datetime.fromisoformat` or `date.fromisoformat` accepts it, and `None` otherwise.

## Tests

HTML, using a small hand-written snippet:
- Text of a matched element, with inner white space collapsed.
- `attr: href` on `/job/101` returns the absolute URL, with `field="url"` and with no field.
- `attr: href` with `regex: "/job/(\\d+)"` and `field="posting_id"` returns `101`, not a URL.
- `:self` with `attr` reads the item's own attribute.
- A selector that matches nothing returns `None`.
- `regex: "/job/(\\d+)"` on an `href` returns the digits. A pattern with no group returns the whole match. A pattern that does not match returns `None`.
- `regex: "(a+)+$"` on `"a" * 40 + "b"` returns `None` in under one second.
- `template: "https://x.example.test/jobs/{value}"` on value `a b` gives `.../jobs/a%20b`.
- `field="description"` keeps paragraph breaks and drops a `<script>` inside the element.
- `field="posted_at"` with value `2026-12-01` returns it. With value `yesterday` returns `None`. With `date_format: "%d.%m.%Y"` and value `01.12.2026` returns `2026-12-01`. With a value that does not fit the format returns `None`.
- A 2,000-character title is cut at 1,000.

JSON:
- `path: "$.title"` on `{"title": "X"}` returns `"X"`. A number returns its string. An object returns `None`.
- `field="description"` with `"<p>A</p><p>B</p>"` returns text with `A` and `B` on separate lines.

Others:
- `marker_present` for each of `css`, `path`, `text`, both present and absent.
- `read_count` on `"1,234 jobs"` returns `1234`. On `"no jobs"` returns `None`.
- `select_items` returns 3 elements for 3 rows, and 2 values for a 2-item JSON list.
- `parse_document("", "html")` and `parse_document("{", "json")` raise `ValueError`.

## Done when

- [x] `uv run pytest tests/test_extract.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] `re` from the standard library is not used on recipe patterns anywhere in this file

## Not in this ticket

- Fetching pages, pagination, or merging list and detail fields (T-114, T-115)
- XPath selectors
