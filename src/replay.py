"""Replay: every live recipe read again from the pages it was approved on (RCP-7, SDD 14, SDD 18).

Run `uv run python -m src.cli replay` after every change to `src/engine.py`, `src/extract.py`,
`src/structured.py`, `src/textclean.py` or `src/jsonpath.py`. A replay reads recorded pages only, never
the network, and writes nothing. A difference names a field and a position, never text from a page.
This module must never import ``src.llm``, directly or through another module (AGENTS.md 6).
"""

from src.budget_run import RunBudget
from src.db import connection
from src.engine import detail_pass, detail_url, list_pass
from src.models import RecipeState
from src.page_store import replay_fetcher, url_hash
from src.recipes import recipe_from_row

# The sample's fields a replay must read again, position by position, in this order.
COMPARED_FIELDS = ("url", "title")
NO_PAGES = "no recorded pages"


def _recorded_hashes(recipe_id: int) -> dict[str, set[str]]:
    """The URL hashes of the recipe's recorded pages, by role (`list` or `detail`)."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT role, url_hash FROM recorded_pages WHERE recipe_id = %s", (recipe_id,)
        ).fetchall()
    hashes: dict[str, set[str]] = {"list": set(), "detail": set()}
    for row in rows:
        hashes.setdefault(row["role"], set()).add(row["url_hash"])
    return hashes


def replay_recipe(recipe_row: dict) -> dict:
    """Run the recipe over its recorded pages and compare what it reads with its stored sample.

    The list pass reads as many list pages as were recorded, then the detail pass runs for each job whose
    job page was recorded. Returns `site_id`, `version`, `ok`, `jobs` (how many were read) and
    `differences`, short sentences that name a field and a position.
    """
    result = {
        "site_id": recipe_row["site_id"],
        "version": recipe_row["version"],
        "ok": False,
        "jobs": 0,
        "differences": [],
    }
    recorded = _recorded_hashes(recipe_row["id"])
    if not any(recorded.values()):
        result["differences"] = [NO_PAGES]
        return result
    list_pages = len(recorded["list"])
    if list_pages == 0:
        result["differences"] = ["no recorded list page"]
        return result

    recipe = recipe_from_row(recipe_row)
    # Exactly the list pages that were recorded: a further page was never read, so it is not there.
    limits = recipe.limits.model_copy(update={"max_pages": list_pages})
    budget = RunBudget(limits)
    fetcher = replay_fetcher(recipe_row["id"], budget)
    listing = list_pass(recipe, fetcher, budget)

    differences: list[str] = []
    if listing.stopped_by == "error":
        differences.append(f"the list pass stopped on a list page ({listing.error_reason})")
    read: list[dict[str, str]] = []
    for position, job in enumerate(listing.jobs, start=1):
        fields = dict(job.fields)
        if recipe.detail is not None and url_hash(detail_url(recipe, job)) in recorded["detail"]:
            detail = detail_pass(recipe, job, fetcher, budget)
            if detail.error_reason is None:
                fields = detail.fields
            else:
                reason = detail.error_reason
                differences.append(f"job page at position {position} could not be read ({reason})")
        read.append(fields)
    result["jobs"] = len(read)

    sample = recipe_row["sample"]
    if sample is None:
        differences.append("no stored sample to compare with")
    for position, expected in enumerate((sample or {}).get("jobs", []), start=1):
        if position > len(read):
            differences.append(f"job at position {position} was not read (no url, no title)")
            continue
        for field in COMPARED_FIELDS:
            if read[position - 1].get(field) != expected.get(field):
                differences.append(f"{field} differs at position {position}")

    result["differences"] = differences
    result["ok"] = not differences
    return result


def replay_all() -> list[dict]:
    """Replay every `active` recipe, ordered by site."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM recipes WHERE state = %s ORDER BY site_id, version", (RecipeState.ACTIVE,)
        ).fetchall()
    return [replay_recipe(row) for row in rows]
