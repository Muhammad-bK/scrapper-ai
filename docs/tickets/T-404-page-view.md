# T-404 · Page view for the AI

| | |
| --- | --- |
| Milestone | 4 · AI set-up |
| Stage | S2 |
| Depends on | T-111, T-110, T-109 |
| Requirements | SET-5, SEC-1, SEC-11 |
| Design | SDD 12.4 ("What the AI sees") |
| Size | Medium |
| Network | No |

## Goal

Turn a fetched page into a small, safe outline that shows its structure. The AI sees this outline, never the raw page.

## Files

- Create: `src/page_view.py`, `tests/test_page_view.py`, `data/fixtures/page_view/` (three small hand-made pages)

## Build

```python
def build_page_view(body: str, content_type: str, max_chars: int = 30000) -> str: ...
def html_view(html: str, max_chars: int) -> str: ...
def json_view(text: str, max_chars: int) -> str: ...
```

`build_page_view` calls `json_view` when the content type is `application/json` or ends in `+json`, otherwise `html_view`.

### `html_view`

Parse with `lxml.html`. Then, in this order:

1. Remove these elements with everything inside: `script`, `style`, `noscript`, `template`, `svg`, `iframe`, `object`, `embed`, `form` fields of type `hidden`, and `head` except its `title`.
2. Before removing scripts, note whether a `<script type="application/ld+json">` contains `"JobPosting"`. If so, the view starts with the line `[structured job data: present]`.
3. Remove all comments.
4. On every element, keep only these attributes: `id`, `class`, `href`, `itemprop`, `datetime`. Remove every other attribute. This also removes all `on...` handlers and `style`.
5. Cut every `href` at 200 characters, and every text piece at 80 characters, adding `…` when cut.
6. **Repeated structure.** Among the children of one parent, when more than 3 share the same tag and the same `class`, keep the first 3 and replace the rest with one text line: `[+<n> more <tag class="..."> like these]`.
7. Write the tree as indented HTML, two spaces per level, one element per line.
8. Cut the result at `max_chars` and end it with `[cut]` when it was cut.

### `json_view`

Parse the JSON. Write a skeleton:

- An object shows its keys. A string shows its first 80 characters. A number, boolean or null shows as it is.
- A list shows its first 2 items, then the string `"[+<n> more]"`.
- Below 8 levels of nesting, write `"[deeper]"`.
- Write with `json.dumps(..., indent=1)`. Cut at `max_chars`.
- Text that is not valid JSON gives the first 2,000 characters as plain text.

The view never contains: script code, style rules, comments, hidden form values, or event handlers.

## Tests

- A page with a script holding `SECRET_IN_SCRIPT`, a comment holding `SECRET_IN_COMMENT`, a hidden input with value `SECRET_HIDDEN`, an `onclick="SECRET_ONCLICK"` and a `style` attribute: none of the four strings is in the view, and no `style=` is.
- `id`, `class`, `href`, `itemprop` and `datetime` attributes survive. `data-x` and `src` do not.
- A list of 40 `<li class="job">` shows 3 of them and the line `[+37 more <li class="job"> like these]`.
- A page with a `JobPosting` block starts with `[structured job data: present]`, and none of the block's content is in the view.
- A text of 300 characters is cut at 80 with `…`.
- A 2 MB page gives a view of at most 30,000 characters ending in `[cut]`.
- JSON with a list of 50 jobs shows 2 and `"[+48 more]"`.
- JSON nested 12 levels deep shows `"[deeper]"`.
- Broken JSON gives plain text and does not raise.
- Broken HTML does not raise.
- The view of the `simple_html` list fixture contains the job row class and the link class that its recipe uses.

## Done when

- [x] `uv run pytest tests/test_page_view.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- The prompt around the view (T-410)
- Any AI call
