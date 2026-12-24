"""AI recipe test (E-06): can the AI write a working recipe for hard sites at a known price?

THIS MAKES PAID AI CALLS and reads real sites. Only the owner starts it, and it does nothing without
--confirm-paid-calls. It also needs a database whose name ends in ``_exp`` (migrations applied),
SCRAPER_CONTACT, the key, the model prices and AI_CAP_ATTEMPT_USD=1.00 or more, all in the owner's own
``.env``. It changes no cap: every call goes through the normal budget.

    uv run python -m experiments.ai_recipe_test --sites experiments/input/ai_sites.txt --round 1 \\
        --confirm-paid-calls

The list has one careers URL per line, at most eight. The first is site A, the second B, and so on, so
keep the order between rounds. Each round writes experiments/output/ai_test_round<n>.json, which is
git-ignored and never overwritten. Look at a proposed recipe's sample with

    uv run python -m src.cli show-sample --site <site_id> --version <recipe_version>

and record what you found on the live site in a copy of experiments/ai_audit_template.csv, kept in
experiments/output/. A recipe is valid only when it passed the checks and that comparison was right.

Use the same database for every round: the monthly AI caps are counted in it.
"""

import argparse
import json
import string
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any

from experiments import census
from src import setup_flow
from src.budget import attempt_spent, price_for
from src.config import get_settings
from src.db import connection
from src.fetch import Fetcher
from src.models import AttemptState, Recipe, SiteState
from src.sites import create_site, find_site_by_url, set_site_state
from src.tasks import complete, fail
from src.validate import ValidationReport, validate_recipe
from src.worker import site_lock

DEFAULT_SITES = Path("experiments/input/ai_sites.txt")
DEFAULT_OUT_DIR = Path("experiments/output")

MAX_SITES = 8
ROUNDS = (1, 2, 3)
ATTEMPT_MAX_USD = Decimal("1.00")
ROUND_LIMIT_USD = Decimal("8.00")
OWNER_ID = "ai-recipe-test"
CONFIRM_FLAG = "--confirm-paid-calls"

NOT_SUPPORTED = "not_supported"
SOLVED_WITHOUT_AI = "solved_without_ai"


def score(results: list[dict]) -> dict:
    """The numbers of one round, from its result entries. Money comes back as Decimal."""
    costs = {entry["site"]: Decimal(str(entry["cost_usd"])) for entry in results}
    return {
        "sites_tried": len(results),
        "recipes_proposed": sum(entry["state"] == AttemptState.SUCCEEDED for entry in results),
        "cost_per_site": costs,
        "total_cost_usd": sum(costs.values(), Decimal(0)),
        "highest_site_cost_usd": max(costs.values(), default=Decimal(0)),
    }


def _round_path(out_dir: Path, number: int) -> Path:
    return out_dir / f"ai_test_round{number}.json"


def _check_settings() -> None:
    """Stop before anything is stored, requested or paid for when the run is not set up."""
    census._check_settings()  # the E-02 rule: an _exp database and a contact
    settings = get_settings()
    if not settings.gemini_api_key:
        raise SystemExit("GEMINI_API_KEY is not set. Nothing was done.")
    models = [settings.llm_model, settings.llm_model_strong]
    if any(price_for(model) is None for model in models if model):
        raise SystemExit("A model in the settings has no price. Set its prices. Nothing was done.")
    if settings.ai_cap_attempt_usd < ATTEMPT_MAX_USD:
        raise SystemExit(f"AI_CAP_ATTEMPT_USD must be at least {ATTEMPT_MAX_USD}. Nothing was done.")


def _read_sites(path: Path) -> list[str]:
    """The URLs in list order. A line is never left out, because that would move the letters."""
    lines = [line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines()]
    wanted = [line for line in lines if line and not line.startswith("#")]
    urls = census.read_urls(path)
    if not urls or len(urls) != len(wanted):
        raise SystemExit("The site list is empty, or has a bad or repeated line. Nothing was done.")
    if len(urls) > MAX_SITES:
        raise SystemExit(f"The site list has more than {MAX_SITES} sites. Nothing was done.")
    return urls


def _check_round(out_dir: Path, number: int, urls: list[str]) -> None:
    """A round is run once, and every round asks the same sites."""
    if _round_path(out_dir, number).exists():
        raise SystemExit(f"Round {number} has a result file, which is not overwritten. Nothing was done.")
    for other in ROUNDS:
        path = _round_path(out_dir, other)
        if path.exists() and json.loads(path.read_text(encoding="utf-8"))["sites"] != urls:
            raise SystemExit(f"Round {other} used a different site list. Nothing was done.")


@contextmanager
def _watched_checks() -> Iterator[list[str]]:
    """Yield a list that holds the names of the checks the last submitted recipe failed.

    The attempt report does not keep them, so the loop that set-up runs is given the normal checks with
    a note taken of each answer. Only check names are kept: a check's detail may quote the page.
    """
    failed: list[str] = []
    loop = setup_flow.run_ai_loop

    def checks(recipe: Recipe, site: dict, fetcher: Fetcher) -> ValidationReport:
        report = validate_recipe(recipe, site, fetcher)
        failed[:] = [check.name for check in report.checks if not check.passed]
        return report

    setup_flow.run_ai_loop = partial(loop, validate=checks)
    try:
        yield failed
    finally:
        setup_flow.run_ai_loop = loop


def _register(url: str, letter: str) -> int:
    """The site's id, as a registered site. An earlier round may have left it in another state."""
    site = find_site_by_url(url)
    if site is None:
        return create_site(url, f"Site {letter}", [])
    if site["state"] not in (SiteState.REGISTERED, SiteState.UNSUPPORTED):
        set_site_state(site["id"], SiteState.REGISTERED)
    return site["id"]


def _attempt_numbers(attempt_id: int) -> dict[str, Any]:
    with connection() as conn:
        attempt = conn.execute("SELECT * FROM ai_attempts WHERE id = %s", (attempt_id,)).fetchone()
        tokens = conn.execute(
            "SELECT COALESCE(SUM(input_tokens), 0) AS input, COALESCE(SUM(output_tokens), 0) AS output"
            " FROM ai_calls WHERE attempt_id = %s",
            (attempt_id,),
        ).fetchone()
    report = attempt["report"] or {}
    return {
        "attempt_id": attempt_id,
        "state": attempt["state"],
        "stopped_because": report.get("stopped_because"),
        "budget_cap": report.get("budget_cap"),
        "calls": attempt["calls"],
        "fetches": attempt["fetches"],
        "input_tokens": int(tokens["input"]),
        "output_tokens": int(tokens["output"]),
        "cost_usd": attempt_spent(attempt_id),
    }


def _entry(letter: str, url: str, site_id: int, state: str) -> dict[str, Any]:
    """A result entry for a site with no AI spend yet."""
    return {
        "site": letter,
        "url": url,
        "site_id": site_id,
        "attempt_id": None,
        "state": state,
        "stopped_because": None,
        "budget_cap": None,
        "calls": 0,
        "fetches": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_usd": Decimal(0),
        "failed_checks": [],
        "recipe_version": None,
    }


def _test_site(letter: str, url: str, results: list[dict], save: Callable[[], None]) -> None:
    """Assess one site, run the AI set-up if plain analysis found nothing, and add its entry.

    The entry of an attempt is saved even when the set-up raises: its money is spent either way.
    """
    site_id = _register(url, letter)
    with site_lock(site_id) as taken:
        if not taken:
            raise SystemExit(f"Site {letter} is busy: something else is using this database.")
        assessment = setup_flow.run_assessment(site_id)
        if not assessment["supported"]:
            results.append(_entry(letter, url, site_id, NOT_SUPPORTED))
            return save()
        if assessment["recipe_version"] is not None:
            results.append(_entry(letter, url, site_id, SOLVED_WITHOUT_AI))
            results[-1]["recipe_version"] = assessment["recipe_version"]
            return save()

        attempt_id, task_id = setup_flow.start_setup(site_id, OWNER_ID, ATTEMPT_MAX_USD, None)
        outcome: dict | None = None
        with _watched_checks() as failed:
            try:
                outcome = setup_flow.run_setup(attempt_id)
            finally:
                # The queued task is this run: it is closed here, so no worker runs it again.
                if outcome is None:
                    fail(task_id, "the set-up ended with an error; see the attempt report")
                else:
                    complete(task_id, outcome)
                entry = _entry(letter, url, site_id, "")
                entry.update(_attempt_numbers(attempt_id), failed_checks=list(failed))
                entry["recipe_version"] = None if outcome is None else outcome["recipe_version"]
                results.append(entry)
                save()


def _save(path: Path, number: int, urls: list[str], results: list[dict]) -> None:
    """Write the round so far, so that a stopped run keeps what it learned."""
    totals = score(results)
    data = {
        "round": number,
        "sites": urls,
        "limit_usd": ROUND_LIMIT_USD,
        "stopped_at_limit": totals["total_cost_usd"] > ROUND_LIMIT_USD,
        "score": totals,
        "results": results,
    }
    partly = path.with_suffix(".json.part")
    partly.write_text(json.dumps(data, indent=2, default=str) + "\n", encoding="utf-8")
    partly.replace(path)


def run_round(sites_path: Path, number: int, out_dir: Path = DEFAULT_OUT_DIR) -> list[dict]:
    """One round over the list. It stops when the round's spending passes ROUND_LIMIT_USD."""
    _check_settings()
    urls = _read_sites(sites_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    _check_round(out_dir, number, urls)
    if len(urls) < MAX_SITES:
        print(f"Note: the list has {len(urls)} sites. The pass mark needs {MAX_SITES}.")

    results: list[dict] = []
    save = partial(_save, _round_path(out_dir, number), number, urls, results)
    save()
    for letter, url in zip(string.ascii_uppercase, urls, strict=False):
        _test_site(letter, url, results, save)
        entry = results[-1]
        print(f"{letter}: {entry['state']}, {entry['calls']} calls, {entry['cost_usd']} USD")
        total = score(results)["total_cost_usd"]
        if total > ROUND_LIMIT_USD:
            print(f"Stopped: this round has spent {total} USD, over {ROUND_LIMIT_USD} USD.")
            break
    return results


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m experiments.ai_recipe_test",
        description="Run one round of the AI recipe test. This makes PAID AI calls.",
    )
    parser.add_argument("--sites", type=Path, default=DEFAULT_SITES, help="one URL per line, at most eight")
    parser.add_argument("--round", type=int, choices=ROUNDS, required=True, dest="number")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="where the result file goes")
    parser.add_argument(CONFIRM_FLAG, action="store_true", help="agree that this run costs money")
    args = parser.parse_args(argv)
    if not args.confirm_paid_calls:
        raise SystemExit(f"This run makes paid AI calls. Add {CONFIRM_FLAG} to start it. Nothing was done.")
    results = run_round(args.sites, args.number, args.out_dir)
    totals = score(results)
    print(f"Sites tried: {totals['sites_tried']}")
    print(f"Recipes proposed (not yet audited): {totals['recipes_proposed']}")
    print(f"Total cost: {totals['total_cost_usd']} USD")
    print(f"Highest cost of one site: {totals['highest_site_cost_usd']} USD")


if __name__ == "__main__":
    main()
