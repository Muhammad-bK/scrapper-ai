# T-201 · Vacancy keys and canonical URLs

| | |
| --- | --- |
| Milestone | 2 · Collection and vacancies |
| Stage | S1 |
| Depends on | T-006 |
| Requirements | VAC-1 |
| Design | SDD 8.3, 8.4 |
| Size | Small |
| Network | No |

## Goal

Give every job a stable key, so the same job is recognised on every later run.

## Files

- Create: `src/identity.py`, `tests/test_identity.py`

## Build

```python
def canonical_url(url: str) -> str: ...
def normalize_site_url(url: str) -> str: ...
def list_fingerprint(fields: dict[str, str]) -> str: ...
def assign_keys(jobs: list[dict[str, str]]) -> list[tuple[str, KeyStrength]]: ...
```

`canonical_url`:
1. Lower-case the scheme and the host.
2. Remove the fragment.
3. Remove these query parameters: any that start with `utm_`, and `gclid`, `fbclid`, `ref`, `source`, `src`.
4. Sort the remaining parameters by name, then by value.
5. Remove one trailing `/` from the path, unless the path is just `/`.

`normalize_site_url` does the same and also removes a default port (`:80` for `http`, `:443` for `https`).

`list_fingerprint` is the SHA-256 hex digest of the fields, written as `name=value` lines sorted by name and joined with `\n`.

`assign_keys` takes the field dicts of all jobs of one run and returns one `(key, strength)` per job, in the same order:

| Order | When | Key | Strength |
| --- | --- | --- | --- |
| 1 | The job has a non-empty `posting_id` | `id:<posting_id>` | `strong` |
| 2 | Otherwise, and its canonical URL belongs to no other job in the list | `url:<canonical URL>` | `medium` |
| 3 | Otherwise | `weak:<first 32 hex characters of sha256(title + "\n" + location + "\n" + canonical URL)>` | `weak` |

If two jobs still end up with the same key, the second one gets `#2` added to its key, the third `#3`, and so on.

## Tests

`canonical_url`:
- `HTTPS://Careers.Example.org/Job/1/?utm_source=x&b=2&a=1#top` gives `https://careers.example.org/Job/1?a=1&b=2`. The path keeps its case.
- `https://a.example.test/` stays `https://a.example.test/`.
- `?ref=abc&id=7` keeps only `id=7`.
- Calling it twice gives the same result as calling it once.

`normalize_site_url`:
- `https://a.example.test:443/careers/` gives `https://a.example.test/careers`.

`list_fingerprint`:
- The same fields in a different order give the same fingerprint.
- Changing one value changes it.

`assign_keys`:
- A job with `posting_id: "101"` gets `("id:101", "strong")`.
- A job with no posting id and a unique URL gets `("url:<canonical>", "medium")`.
- Two jobs that share one URL and have different titles both get `weak:` keys, and the two keys differ.
- Two jobs with the same title, location and URL get keys that differ by `#2`.
- The result has the same length and order as the input.

## Done when

- [ ] `uv run pytest tests/test_identity.py` passes
- [ ] `uv run ruff check src tests` reports no problems
- [ ] The module imports only the standard library and `src.models`

## Not in this ticket

- Deciding whether two vacancies on **different** sites are the same job. Job Engine decides that
- Storing keys (T-206)
