# T-101 · Recipe models

| | |
| --- | --- |
| Milestone | 1 · Engine core |
| Stage | S1 |
| Depends on | T-006 |
| Requirements | RCP-1, SEC-6 |
| Design | SDD 5.2, 5.3 |
| Size | Medium |
| Network | No |

## Goal

Define the recipe as typed data that rejects anything outside its shape.

## Files

- Change: `src/models.py` (add to it; keep the enums from T-006)
- Create: `tests/test_recipe_models.py`

## Build

1. Copy the models from SDD section 5.2 into `src/models.py`: `FieldName`, `Extractor`, `FieldRule`, `Marker`, `Pagination`, `Listing`, `Detail`, `Limits`, `Recipe`. Keep every name, type, default and limit as written.
2. Every model sets `model_config = ConfigDict(extra="forbid")`.
3. Add validators for rules R1 to R13 from SDD section 5.3. Each failed rule raises `ValueError` whose message starts with the rule number, for example `"R9: listing.fields must include title and url"`.
4. For R4, compile with `regex.compile(pattern)` from the `regex` library and turn its error into `ValueError`.
5. Add `def recipe_hosts(recipe: Recipe) -> set[str]`: the lower-case host of every start URL, plus the host of `detail.url_template` when it is set.

Where the rules live:

| Rules | Model |
| --- | --- |
| R1, R2, R4, R5 | `Extractor` |
| R7 | `Marker` |
| R10 | `Pagination` |
| R8 (listing part), R9 | `Listing` |
| R3, R6 for detail fields | `Detail` |
| R6 for listing fields, R8, R11, R12, R13 | `Recipe` |

## Tests

Build one valid recipe as a Python dict (use the example in SDD 5.1). Each test below changes one thing and checks the result.

- The valid recipe loads, and `Recipe.model_validate(recipe.model_dump())` gives an equal object.
- An unknown key anywhere (top level, in `listing`, in a field rule) is rejected.
- One test per rule R1 to R13: break that rule and assert the error message contains its number.
- `schema_version: 2` is rejected.
- A field named `salary` is rejected (it is not a `FieldName`).
- A `css` value of 301 characters is rejected.
- `limits.max_requests: 5000` is rejected.
- `recipe_hosts` returns `{"careers.example.org"}` for the example.

## Done when

- [ ] `uv run pytest tests/test_recipe_models.py` passes, with at least 20 tests
- [ ] `uv run ruff check src tests` reports no problems
- [ ] The models match SDD 5.2 name for name

## Not in this ticket

- Reading a recipe from a file (T-102)
- Checking recipe hosts against a site (T-203)
- Running a recipe (T-114, T-115)
- Any field, option or pagination kind that SDD 5 does not list. If one seems needed, stop and report
