# T-111 · Text cleaning

| | |
| --- | --- |
| Milestone | 1 · Engine core |
| Stage | S1 |
| Depends on | T-001 |
| Requirements | RCP-3 (the engine's cleaning step) |
| Design | SDD 7.5 |
| Size | Small |
| Network | No |

## Goal

Turn page content into clean plain text, and nothing more. The scraper does not interpret meaning.

## Files

- Create: `src/textclean.py`, `tests/test_textclean.py`

## Build

```python
def clean_text(value: str, max_chars: int | None = None) -> str: ...
def html_to_text(html: str) -> str: ...
def main_text(page_html: str) -> str | None: ...
def looks_like_html(value: str) -> bool: ...
```

`clean_text`:
1. Normalise to Unicode NFC.
2. Remove control characters except newline and tab.
3. Turn every run of spaces and tabs into one space. Turn three or more newlines into two.
4. Strip the ends.
5. If `max_chars` is given and the text is longer, cut it at `max_chars`.

`html_to_text`:
1. Parse with `lxml.html.fromstring`. An empty or white-space-only input returns `""`.
2. Remove `script`, `style`, `noscript` and `template` elements, and comments.
3. Put a newline before and after block elements: `p`, `div`, `br`, `li`, `ul`, `ol`, `h1` to `h6`, `tr`, `table`, `section`, `article`, `header`, `footer`, `blockquote`, `pre`. Put `- ` before the text of each `li`.
4. Take the text and pass it through `clean_text`.

`main_text` returns `trafilatura.extract(page_html)` passed through `clean_text`, or `None` when trafilatura finds nothing.

`looks_like_html` is true when the value contains something shaped like a tag: the pattern `<[a-zA-Z/][^>]*>`.

## Tests

- `clean_text("  a \t b \n\n\n\n c  ")` returns `"a b\n\nc"`.
- `clean_text("x" * 10, max_chars=4)` returns `"xxxx"`.
- A string holding a zero byte and a bell character comes back without them.
- `html_to_text("<p>One</p><p>Two</p>")` returns `"One\nTwo"` (one or two newlines between are both fine; assert both words are on different lines).
- `html_to_text("<ul><li>A</li><li>B</li></ul>")` contains `- A` and `- B` on separate lines.
- `html_to_text("<div>Hi<script>alert(1)</script><style>p{}</style></div>")` returns `"Hi"`.
- `html_to_text("")` returns `""`.
- `html_to_text("plain words")` returns `"plain words"`.
- `looks_like_html("<p>x</p>")` is true. `looks_like_html("3 < 5 and 6 > 2")` is false.
- `main_text` on a page with a long article body returns text that contains a sentence from that body. On `"<html></html>"` it returns `None`.

## Done when

- [x] `uv run pytest tests/test_textclean.py` passes
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Translating, classifying, or mapping values to fixed lists. That is Job Engine's job
- Matching keywords (T-205)
