# T-203 · Recipe storage and decisions

| | |
| --- | --- |
| Milestone | 2 · Collection and vacancies |
| Stage | S1 |
| Depends on | T-202, T-101 |
| Requirements | RCP-1, SET-2 |
| Design | SDD 4.3, 5.3, 12.9 |
| Size | Medium |
| Network | No |

## Goal

Store each recipe as a numbered version for its site, and record the user's approve or reject decision.

## Files

- Create: `src/recipes.py`, `tests/test_recipes.py`

## Build

```python
def save_recipe(site_id: int, recipe: Recipe, origin: RecipeOrigin) -> dict: ...
def get_recipe(site_id: int, version: int) -> dict | None: ...
def get_active_recipe(site_id: int) -> dict | None: ...
def recipe_from_row(row: dict) -> Recipe: ...
def store_sample(recipe_id: int, sample: dict, validation: dict | None = None) -> None: ...
def decide_recipe(site_id: int, version: int, approve: bool, owner_id: str) -> dict: ...
```

`save_recipe`, in one transaction:
1. Lock the site row with `SELECT ... FOR UPDATE`. An unknown site raises `ValueError("site not found")`.
2. Every host in `recipe_hosts(recipe)` must be in the site's `allowed_hosts`. Otherwise raise `ValueError("host not allowed for this site: <host>")`.
3. `version` is the site's highest version plus 1, starting at 1.
4. Insert with `state = 'proposed'`, `body = recipe.model_dump(mode="json")`, the given `origin`.
5. If the site's state is `registered` or `setting_up`, set it to `awaiting_approval`. Leave any other state alone.
6. Return the new row as a dict.

`decide_recipe`, in one transaction:
1. Load the recipe. Unknown: `ValueError("recipe not found")`. State not `proposed`: `ValueError("recipe is not waiting for a decision")`.
2. **Approve:** set the site's current `active` recipe, if any, to `superseded`. Set this one to `active` and `proven = true`. Set `decided_at = now()` and `decided_by = owner_id`. Set the site's state to `active`, `consecutive_failures = 0` and `next_run_at = now()`.
3. **Reject:** set this one to `rejected`, with `decided_at` and `decided_by`. If the site's state is `awaiting_approval`: set it to `active` when it still has an active recipe, otherwise to `registered`. Leave any other state alone. A failing site that waits for a repair must stay `needs_attention` when the proposal is rejected. Delete this recipe's rows in `recorded_pages`.
4. Return the recipe row.

`recipe_from_row` returns `Recipe.model_validate(row["body"])`.

`store_sample` writes the `sample` and `validation` columns.

## Tests

With the `db` fixture and a site whose `allowed_hosts` is `["careers.example.test"]`:

- The first `save_recipe` returns version 1 and state `proposed`. The site becomes `awaiting_approval`.
- The second returns version 2.
- A recipe whose start URL is on `other.example.test` raises, and no row is written.
- `recipe_from_row(get_recipe(...))` equals the recipe that was saved.
- `get_active_recipe` is `None` before any approval.
- Approving version 1 makes it `active` and `proven`, the site `active`, and sets `next_run_at`.
- Approving version 2 afterwards makes version 1 `superseded` and version 2 `active`.
- Rejecting a proposed version while another is active leaves the site `active`.
- Rejecting the only version sets the site back to `registered`.
- A site set to `needs_attention` by hand, with an active recipe and a new proposed version: rejecting the proposal leaves it `needs_attention`. Approving it makes the site `active` with `consecutive_failures == 0`.
- Deciding the same version twice raises.
- Deciding version 99 raises.
- `store_sample` then `get_recipe` returns the stored sample.

## Done when

- [x] `uv run pytest tests/test_recipes.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] At no point can a site have two `active` recipes

## Not in this ticket

- Running a sample (T-211)
- Rollback to an earlier version (T-601)
- API routes (T-301)
