# T-006 · Fixed word lists

| | |
| --- | --- |
| Milestone | 0 · Foundation |
| Stage | S1 |
| Depends on | T-004 |
| Requirements | COL-3 (outcomes and reasons) |
| Design | SDD 4.2 |
| Size | Small |
| Network | No |

## Goal

Put every fixed list of words into `src/models.py` as an enum, so the code, the database and the interface spell them the same way.

## Files

- Create: `src/models.py`, `tests/test_word_lists.py`

## Build

Create one `StrEnum` per row of the table in SDD section 4.2. The member name is the value in upper case.

| Enum | Row in SDD 4.2 |
| --- | --- |
| `SiteState` | Site state |
| `WatchStatus` | Watch status |
| `RecipeState` | Recipe state |
| `RecipeOrigin` | Recipe origin |
| `RunKind` | Run kind |
| `Outcome` | Outcome |
| `Reason` | Reason |
| `Completeness` | Completeness |
| `KeyStrength` | Key strength |
| `DetailState` | Detail state |
| `VacancyStatus` | Vacancy status |
| `VacancyEvent` | Vacancy event |
| `TaskKind` | Task kind |
| `TaskState` | Task state |

Example: `Outcome.SUCCESSFUL_EMPTY == "successful_empty"`.

## Tests

- For each enum, the set of values equals the list in SDD 4.2. Write each expected list out in the test.
- With the `db` fixture: for `sites.state`, `runs.outcome`, `runs.reason`, `tasks.kind` and `vacancies.detail_state`, read the `CHECK` constraint text from `pg_get_constraintdef` and assert every enum value appears in it.

## Done when

- [ ] `uv run pytest tests/test_word_lists.py` passes
- [ ] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Recipe models (T-101)
- The `Criteria` model (T-202)
