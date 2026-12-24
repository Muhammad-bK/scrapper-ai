# T-110 · JSON paths

| | |
| --- | --- |
| Milestone | 1 · Engine core |
| Stage | S1 |
| Depends on | T-001 |
| Requirements | RCP-3 |
| Design | SDD 7.3 |
| Size | Small |
| Network | No |

## Goal

Read values out of parsed JSON with a small, safe path language, without adding a library.

## Files

- Create: `src/jsonpath.py`, `tests/test_jsonpath.py`

## Build

```python
def find(data: Any, path: str) -> list[Any]: ...
def check_path(path: str) -> None: ...   # raises ValueError if the path is not supported
```

Supported forms, and nothing else:

| Form | Meaning |
| --- | --- |
| `$` | The whole document. Every path starts with it |
| `.key` | A key of an object. `key` uses letters, digits, `_` and `-` |
| `['key']` | A key of an object, for keys with other characters. Single quotes only |
| `[0]` | An item of a list, by position. Zero or a positive number |
| `[*]` | Every item of a list |

- `find` returns every value the path reaches, in order. A path that reaches nothing returns `[]`. It never raises for a missing key, a wrong type or a position past the end.
- `check_path` raises `ValueError("unsupported JSON path: ...")` for anything outside the table: filters (`?()`), `..`, slices, negative positions, wildcards on objects, functions.
- `find` calls `check_path` first.
- Parse the path with a small hand-written loop or one anchored regular expression per step. Do not use `eval` and do not import a JSON-path package.

## Tests

With `data = {"total": 3, "jobs": [{"id": "a", "tags": ["x", "y"]}, {"id": "b"}], "odd key": {"v": 1}}`:

- `$` returns `[data]`.
- `$.total` returns `[3]`.
- `$.jobs[*].id` returns `["a", "b"]`.
- `$.jobs[0].tags[1]` returns `["y"]`.
- `$.jobs[*].tags[*]` returns `["x", "y"]`.
- `$['odd key'].v` returns `[1]`.
- `$.missing.deeper` returns `[]`.
- `$.jobs[9]` returns `[]`.
- `$.total[0]` returns `[]`.
- These raise `ValueError`: `jobs`, `$..id`, `$.jobs[?(@.id)]`, `$.jobs[-1]`, `$.jobs[0:2]`, `$.*`, an empty string.

## Done when

- [x] `uv run pytest tests/test_jsonpath.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] The module is under 80 lines and imports only the standard library

## Not in this ticket

- Any path form not in the table. If a real site needs one, that is a new ticket
