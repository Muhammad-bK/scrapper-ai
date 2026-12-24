"""The hand-written sites in data/fixtures/: a fetcher and a recipe for each one (SDD 18)."""

from pathlib import Path

from src.budget_run import RunBudget
from src.fetch import RecordedFetcher
from src.models import Recipe
from src.recipe_io import load_recipe_file

FIXTURES = Path(__file__).resolve().parent.parent / "data" / "fixtures"


def fixture_fetcher(name: str, budget: RunBudget | None = None) -> RecordedFetcher:
    return RecordedFetcher.from_directory(FIXTURES / name, budget)


def fixture_recipe(name: str) -> Recipe:
    return load_recipe_file(FIXTURES / name / "recipe.yaml")
