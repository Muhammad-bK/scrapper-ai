# T-005 · Scrubbed logging

| | |
| --- | --- |
| Milestone | 0 · Foundation |
| Stage | S1 |
| Depends on | T-001 |
| Requirements | SEC-8, OPS-2 |
| Design | SDD 17 |
| Size | Small |
| Network | No |

## Goal

Provide one function that removes secrets from text, and one way to get a logger, so nothing sensitive is ever stored or printed.

## Files

- Create: `src/logsafe.py`, `tests/test_logsafe.py`

## Build

```python
def scrub(text: str, max_chars: int = 2000) -> str: ...
def get_logger(name: str) -> logging.Logger: ...
```

`scrub` applies these steps in order:

1. In every `http://` or `https://` URL, remove everything from `?` to the end of the URL. Keep the rest of the URL.
2. Replace the value after `Authorization:` (to the end of the line) with `[removed]`.
3. Replace the value after `Bearer ` with `[removed]`.
4. Replace the value after `key=`, `token=`, `secret=`, `password=`, `api_key=` or `apikey=` (any case) with `[removed]`. The value ends at white space, `&`, a quote, or the end of the text.
5. Replace anything shaped like an email address with `[email]`.
6. If the result is longer than `max_chars`, cut it and add `…`.

`get_logger(name)` returns `logging.getLogger("scraper." + name)`. On first use it sets up one handler on the `scraper` logger: level `INFO`, format `%(asctime)s %(levelname)s %(name)s %(message)s`, written to standard error.

Use Python's own `re` here. The inputs are our own text, never a recipe pattern.

## Tests

- `scrub("GET https://a.example/jobs?page=2&token=abc failed")` contains `https://a.example/jobs` and does not contain `page=2` or `abc`.
- `scrub("Authorization: Bearer abc.def")` does not contain `abc.def`.
- `scrub("password=hunter2 next")` does not contain `hunter2` and still contains `next`.
- `scrub("mail someone@example.com now")` contains `[email]`.
- A 5,000-character input comes back at most 2,001 characters long.
- Text with nothing sensitive comes back unchanged.
- `get_logger("x").name == "scraper.x"`, and calling it twice adds only one handler.

## Done when

- [ ] `uv run pytest tests/test_logsafe.py` passes
- [ ] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Structured or JSON logs
- Sending logs anywhere
