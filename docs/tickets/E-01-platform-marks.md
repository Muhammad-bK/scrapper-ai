# E-01 · Platform marks

| | |
| --- | --- |
| Milestone | E · Experiment |
| Stage | S0 |
| Depends on | T-001 |
| Requirements | REG-3 |
| Design | SDD 12.2 |
| Size | Small |
| Network | No |

## Goal

Recognise the well-known job platforms from a URL or a page, with a plain list of marks. The assessment and the site census use it.

## Files

- Create: `src/platforms.py`, `tests/test_platforms.py`

## Build

```python
PLATFORM_MARKS: dict[str, list[str]]
def detect_platform(url: str, page_text: str = "") -> str | None: ...
```

`PLATFORM_MARKS` maps a platform name to text marks. A mark is a plain piece of text, in lower case, that appears in the URL or in the page.

| Platform | Marks |
| --- | --- |
| `greenhouse` | `boards.greenhouse.io`, `job-boards.greenhouse.io`, `greenhouse.io/embed` |
| `lever` | `jobs.lever.co` |
| `workday` | `myworkdayjobs.com`, `myworkdaysite.com` |
| `smartrecruiters` | `jobs.smartrecruiters.com`, `careers.smartrecruiters.com` |
| `personio` | `.jobs.personio.de`, `.jobs.personio.com` |
| `ashby` | `jobs.ashbyhq.com` |
| `recruitee` | `.recruitee.com` |
| `successfactors` | `successfactors.com`, `successfactors.eu` |
| `softgarden` | `softgarden.io` |
| `teamtailor` | `teamtailor.com` |
| `workable` | `apply.workable.com` |
| `bamboohr` | `bamboohr.com/careers`, `bamboohr.com/jobs` |
| `icims` | `icims.com` |
| `taleo` | `taleo.net` |
| `join` | `join.com/companies` |
| `rexx` | `rexx-systems.com` |

`detect_platform`:
1. Look for each mark in the lower-cased URL. The first platform with a hit wins, in the order of the table.
2. If none, look in the first 200,000 characters of the lower-cased page text.
3. Otherwise `None`.

This is a label only. It decides nothing by itself. Which platforms Job Engine reads with its own connectors is Job Engine's business, and is not stored here.

## Tests

- One URL per platform returns that platform.
- `https://careers.example.test/jobs` with an empty page returns `None`.
- A custom URL whose page embeds `boards.greenhouse.io` returns `greenhouse`.
- Upper-case letters in the URL do not matter.
- Every platform in the table has at least one mark, and every mark is lower case.

## Done when

- [ ] `uv run pytest tests/test_platforms.py` passes
- [ ] `uv run ruff check src tests` reports no problems
- [ ] `src/platforms.py` imports nothing from the project

## Not in this ticket

- Recipes or templates for any platform
- Fetching anything
