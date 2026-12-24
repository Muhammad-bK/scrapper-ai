"""Freshness snapshot (E-03): read each recipe's job list once and add one line per site to a file.

Only the owner starts it, four times a day for seven days. It makes no AI call, reads list pages only, and
writes no title and no page content. The recipes and the output are the owner's own and are git-ignored.
The database is the same kind as E-02's: its name ends in ``_exp`` and the migrations are applied.

    uv run python -m experiments.snapshot --recipes experiments/input/recipes \\
        --out experiments/output/snapshots.jsonl
"""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from experiments import census
from src.budget_run import RunBudget
from src.engine import list_pass
from src.fetch import LiveFetcher
from src.identity import assign_keys
from src.models import Recipe, recipe_hosts
from src.recipe_io import load_recipe_file
from src.sites import create_site, find_site_by_url, get_site

DEFAULT_RECIPES = Path("experiments/input/recipes")
DEFAULT_OUT = Path("experiments/output/snapshots.jsonl")


def load_recipes(folder: Path) -> list[tuple[str, Recipe]]:
    """Every recipe file of the folder with its label, the file name. A bad file stops the run."""
    paths = sorted(path for path in folder.glob("*") if path.suffix in (".yaml", ".yml"))
    if not paths:
        raise SystemExit("No recipe file (.yaml or .yml) was found. Nothing was done.")
    recipes = []
    for path in paths:
        try:
            recipes.append((path.name, load_recipe_file(path)))
        except ValueError as exc:
            raise SystemExit(f"{path.name} is not a valid recipe. Nothing was done.\n{exc}") from exc
    return recipes


def take_snapshot(label: str, recipe: Recipe) -> dict[str, Any]:
    """Run the list pass of one recipe and return its line. The site row is made on the first run."""
    start_url = recipe.start_urls[0]
    site = find_site_by_url(start_url)
    if site is None:
        site = get_site(create_site(start_url, label, sorted(recipe_hosts(recipe))))
    budget = RunBudget(recipe.limits)
    fetcher = LiveFetcher(site["id"], site["allowed_hosts"], budget)
    taken_at = datetime.now(UTC).isoformat(timespec="seconds")
    result = list_pass(recipe, fetcher, budget)
    if result.error_reason is not None:
        print(f"{label}: {result.error_reason.value} ({result.error_detail})")
    return {
        "time": taken_at,
        "site": label,
        "anchors_ok": result.anchors_ok,
        "stopped_by": result.stopped_by,
        "site_count": result.site_count,
        "keys": [key for key, _strength in assign_keys([job.fields for job in result.jobs])],
    }


def run_snapshot(recipes_path: Path, out_path: Path) -> None:
    """One line for each recipe file, written as soon as that site is read."""
    census._check_settings()  # the E-02 rule: an _exp database and a contact, or nothing is done
    recipes = load_recipes(recipes_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("a", encoding="utf-8") as file:
        for label, recipe in recipes:
            line = take_snapshot(label, recipe)
            file.write(json.dumps(line) + "\n")
            file.flush()
            print(f"{label}: {len(line['keys'])} jobs, stopped by {line['stopped_by']}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m experiments.snapshot", description="Take one snapshot of each recipe's job list."
    )
    parser.add_argument("--recipes", type=Path, default=DEFAULT_RECIPES, help="folder of recipe files")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="the file the lines are added to")
    args = parser.parse_args(argv)
    run_snapshot(args.recipes, args.out)


if __name__ == "__main__":
    main()
