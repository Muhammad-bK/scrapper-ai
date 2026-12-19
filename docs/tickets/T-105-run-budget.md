# T-105 · Run budget

| | |
| --- | --- |
| Milestone | 1 · Engine core |
| Stage | S1 |
| Depends on | T-101 |
| Requirements | RCP-6 |
| Design | SDD 6.1 |
| Size | Small |
| Network | No |

## Goal

Count what one run uses, and say when it has reached a limit.

## Files

- Create: `src/budget_run.py`, `tests/test_budget_run.py`

## Build

```python
class RunBudget:
    def __init__(self, limits: Limits, clock: Callable[[], float] = time.monotonic): ...
    pages: int
    requests: int
    bytes: int
    def charge(self, bytes_read: int) -> None: ...   # one request was made
    def charge_page(self) -> None: ...               # one list page was read
    def exhausted(self) -> str | None: ...
    def pages_left(self) -> bool: ...                # may another list page be read?
```

- The clock is read once in `__init__` as the start time.
- `charge` adds 1 to `requests` and `bytes_read` to `bytes`.
- `charge_page` adds 1 to `pages`.
- `exhausted` returns the name of the first limit that is reached, checked in this order, or `None`:

| Returns | When |
| --- | --- |
| `"max_seconds"` | `clock() - start >= limits.max_seconds` |
| `"max_requests"` | `requests >= limits.max_requests` |
| `"max_megabytes"` | `bytes >= limits.max_megabytes * 1_000_000` |

- `pages_left` returns `pages < limits.max_pages`.

The page limit is **not** part of `exhausted`. It only limits list pages. After the last allowed list page, the job pages must still be readable, so only the list pass asks `pages_left`.

The fetcher and the engine import `RunBudget` from this module.

## Tests

- A fresh budget is not exhausted.
- After `max_requests` charges it returns `"max_requests"`.
- After `max_pages` page charges, `pages_left()` is false and `exhausted()` is still `None`.
- A fresh budget has `pages_left()` true.
- Charging `max_megabytes * 1_000_000` bytes returns `"max_megabytes"`.
- With a fake clock that jumps past `max_seconds` it returns `"max_seconds"`, even when other limits are also reached.

## Done when

- [ ] `uv run pytest tests/test_budget_run.py` passes
- [ ] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Money. AI spending is `src/budget.py` (T-403)
- Per-site daily request counts (T-108)
