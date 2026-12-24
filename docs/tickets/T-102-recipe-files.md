# T-102 · Recipe files

| | |
| --- | --- |
| Milestone | 1 · Engine core |
| Stage | S1 |
| Depends on | T-101 |
| Requirements | SET-1 |
| Design | SDD 5.1 |
| Size | Small |
| Network | No |

## Goal

Let a person write a recipe as a YAML file and check it from the command line.

## Files

- Create: `src/recipe_io.py`, `recipes/README.md`, `recipes/example.yaml`, `tests/test_recipe_io.py`

## Build

```python
def parse_recipe(data: Any) -> Recipe: ...
def load_recipe_file(path: Path) -> Recipe: ...
def recipe_errors(data: Any) -> list[str]: ...
```

- `load_recipe_file` reads the file with `yaml.safe_load` and calls `parse_recipe`. Never use `yaml.load`.
- `parse_recipe` returns `Recipe.model_validate(data)`.
- `recipe_errors` returns one plain line per problem, such as `listing.fields: R9: listing.fields must include title and url`. An empty list means the recipe is valid. It never raises for a bad recipe.
- `load_recipe_file` raises `ValueError("YAML: <short reason>")` for a file that is not valid YAML, and `ValueError("file is larger than 100,000 bytes")` for a file that is too large. It checks the size before it reads the file. A recipe that breaks a rule raises Pydantic's `ValidationError`, which is a `ValueError` too.
- The command line catches these: one line starting with `YAML:`, one line for a file that is too large, or the lines from `recipe_errors` for a recipe that breaks a rule.
- Command line: `uv run python -m src.recipe_io <file>` prints `OK` and exits with 0, or prints the error lines and exits with 1.

`recipes/example.yaml` is the example from SDD 5.1, unchanged.

`recipes/README.md` explains in plain words, in under 60 lines: what a recipe is, the meaning of each part (take it from the table in SDD 5.4), how to check a file, and that a recipe is data and can never run code.

## Tests

- `recipes/example.yaml` loads.
- A YAML file with a tab error gives one line starting with `YAML:`.
- A recipe that breaks R9 gives a line containing `R9`.
- A YAML file using a Python object tag (`!!python/object/apply:os.system`) is refused and nothing runs.
- The command exits with 0 for the example and 1 for a broken file. Use `subprocess.run` with `sys.executable -m src.recipe_io`.

## Done when

- [x] `uv run pytest tests/test_recipe_io.py` passes
- [x] `uv run python -m src.recipe_io recipes/example.yaml` prints `OK`
- [x] `uv run ruff check src tests` reports no problems

## Not in this ticket

- Storing a recipe in the database (T-203)
- A recipe for any real site (T-306)
