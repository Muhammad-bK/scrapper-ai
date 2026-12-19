# T-205 · The loose filter

| | |
| --- | --- |
| Milestone | 2 · Collection and vacancies |
| Stage | S1 |
| Depends on | T-202 |
| Requirements | DEL-3 |
| Design | SDD 9.2 |
| Size | Small |
| Network | No |

## Goal

Decide whether a vacancy matches a watch's shared criteria. When in doubt, the answer is yes.

## Files

- Create: `src/matching.py`, `tests/test_matching.py`

## Build

```python
REMOTE_WORDS = ("remote", "home office", "homeoffice", "work from home", "telecommute")

def fold(text: str) -> str: ...
def contains_keyword(text: str, keyword: str) -> bool: ...
def title_could_match(criteria: Criteria, title: str) -> bool: ...
def matches(criteria: Criteria, title: str, description: str | None, location: str | None,
            employment_type: str | None, work_arrangement: str | None) -> bool: ...
```

- `fold`: lower-case with `casefold()`, decompose with Unicode NFKD, drop combining marks, and replace `ß` with `ss`. So `München` becomes `munchen`.
- `contains_keyword`: true when the folded keyword appears in the folded text as whole words. Before and after the keyword there must be the start or end of the text, or a character that is not a letter or digit. Build the check with `re.escape` on the folded keyword. An empty keyword is false.
- `title_could_match`: checks 1 and 2 of the table below, looking at the title only.
- `matches`: all four checks must pass.

| # | Check | Passes when |
| --- | --- | --- |
| 1 | Role | `role_keywords` is empty, or one keyword is in the title or the description |
| 2 | Excluded titles | No `excluded_title_keywords` entry is in the title |
| 3 | Location | `locations` is empty; or `location` is empty; or one entry is in `location`; or `remote` is true and one of `REMOTE_WORDS` is in `location` or `work_arrangement` |
| 4 | Employment type | `employment_types` is empty; or `employment_type` is empty; or one entry is in `employment_type` |

`seniority` and `languages` are not used here. Do not add checks for them.

Using Python's `re` is fine in this file. The keywords are escaped and are never used as patterns.

## Tests

`fold` and `contains_keyword`:
- `fold("München Straße")` is `"munchen strasse"`.
- `contains_keyword("Senior Java Developer", "java")` is true.
- `contains_keyword("JavaScript Developer", "java")` is false.
- `contains_keyword("C++ Engineer", "c++")` is true.
- `contains_keyword("Werkstudent (m/w/d)", "werkstudent")` is true.
- `contains_keyword("anything", "")` is false.

`matches`:
- Empty criteria match everything.
- Role keyword in the title: match. Only in the description: match. In neither: no match.
- An excluded word in the title: no match, even when a role keyword is there too.
- An excluded word only in the description: match.
- Locations `["Munich"]` with vacancy location `"Munich, Germany"`: match. With `"Berlin"`: no match. With no vacancy location: match.
- Locations `["Munich"]`, `remote=True`, vacancy location `"Remote (EU)"`: match. With `remote=False`: no match.
- `remote=True` and `work_arrangement="TELECOMMUTE"`: match.
- Employment types `["part-time"]` with vacancy value `"Part-time, temporary"`: match. With `"Full-time"`: no match. With none: match.
- `seniority=["senior"]` and a junior title: still a match.

`title_could_match`:
- With role keyword `"python"`: title `"Python Developer"` true, title `"Office Manager"` false.
- With no role keywords: every title is true unless an excluded word is in it.

## Done when

- [ ] `uv run pytest tests/test_matching.py` passes, with at least 22 tests
- [ ] `uv run ruff check src tests` reports no problems
- [ ] The module is pure: no database, no network, no settings

## Not in this ticket

- Synonyms, translations, stemming, or scoring. Job Engine rates jobs
- Filtering on seniority or languages
