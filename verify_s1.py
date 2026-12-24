"""Stage S1 check: one command that proves stage S1 works end to end (ticket T-307, SDD 18).

    uv run python verify_s1.py

Prints `PASS <name>` or `FAIL <name>: <why>` for each check, then a summary line. Exits with 0 only
when every check passed. No network and no AI: every page comes from the hand-written fixtures in
`data/fixtures/` through `RecordedFetcher`.

The script makes its own throwaway database `job_scraper_test_<random>` on `TEST_DATABASE_URL`, points
`DATABASE_URL` at it for this process only, and drops it at the end, also after a failure. It refuses
to run against any database whose name does not start with `job_scraper_test_`.
"""

import json
import os
import re
import secrets
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import yaml
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from src.collect import collect_site
from src.config import get_settings, reset_settings_cache
from src.db import connection
from src.delivery import pull
from src.fetch import RecordedFetcher
from src.migrate import migrate
from src.models import Criteria, RecipeOrigin
from src.recipe_io import load_recipe_file, recipe_errors
from src.recipes import decide_recipe, get_active_recipe, get_recipe, save_recipe
from src.runs import get_run
from src.sample import sample_recipe
from src.sites import create_site, create_watch

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "data" / "fixtures"
CONTRACT_FILE = ROOT / "docs" / "openapi.json"

TEST_DB_PREFIX = "job_scraper_test_"
_TEST_DB_NAME = re.compile(r"job_scraper_test_[0-9a-f]{12}")

OWNER = "demo"
OTHER_OWNER = "someone-else"
STUDENT_OWNER = "demo-student"
HOST = "careers.example.test"
JSON_HOST = "api.example.test"
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
FIRST_LIST_URL = f"https://{HOST}/jobs?page=1"

# What the checks hand to each other: site, watch and recipe ids, and the first pull's cursor.
state: dict[str, Any] = {}


class RefusedDatabase(Exception):
    """The script was about to touch a database that is not a throwaway test database."""


def checked_name(name: str) -> str:
    """The name itself, when it is a throwaway test database. Refuses every other name."""
    if not name.startswith(TEST_DB_PREFIX) or not _TEST_DB_NAME.fullmatch(name):
        raise RefusedDatabase(f"refusing to use database {name!r}: only {TEST_DB_PREFIX}<random> is allowed")
    return name


def database_name(url: str) -> str:
    return conninfo_to_dict(url).get("dbname") or ""


def guard_database_url() -> None:
    """Refuse to go on unless DATABASE_URL, as the service reads it, names a throwaway test database."""
    checked_name(database_name(get_settings().database_url))


# --- Helpers ---


def fetcher(name: str) -> RecordedFetcher:
    return RecordedFetcher.from_directory(FIXTURES / name)


def fixture_pages(name: str) -> dict[str, tuple[str, str]]:
    directory = FIXTURES / name
    entries = json.loads((directory / "pages.json").read_text(encoding="utf-8"))
    return {
        entry["url"]: (entry["content_type"], (directory / entry["file"]).read_text(encoding="utf-8"))
        for entry in entries
    }


def all_vacancies() -> list[dict]:
    with connection() as conn:
        return conn.execute("SELECT * FROM vacancies ORDER BY id").fetchall()


def site_vacancies(site_id: int) -> list[dict]:
    return [row for row in all_vacancies() if row["site_id"] == site_id]


def approved_site(name: str, host: str, owner: str = OWNER) -> tuple[int, int]:
    """A fixture site with its recipe approved and one watch with empty criteria: (site id, watch id)."""
    recipe = load_recipe_file(FIXTURES / name / "recipe.yaml")
    site_id = create_site(recipe.start_urls[0], f"Invented {name}", [host])
    row = save_recipe(site_id, recipe, RecipeOrigin.HAND)
    decide_recipe(site_id, row["version"], True, owner)
    watch_id = create_watch(site_id, owner, Criteria())
    return site_id, watch_id


def run_fresh(code: str) -> str:
    """Run a line of Python in a new interpreter and return what it printed."""
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120, check=False
    )
    assert result.returncode == 0, f"the fresh interpreter failed: {result.stderr.strip()[-300:]}"
    return result.stdout.strip()


# --- The checks. Each returns None or raises AssertionError with a plain message. ---


def check_migrations() -> None:
    guard_database_url()
    applied = migrate()
    assert applied, "no migration was applied to the empty database"
    assert migrate() == [], "a second migrate() applied migrations again"


def check_create() -> None:
    recipe = load_recipe_file(FIXTURES / "simple_html" / "recipe.yaml")
    site_id = create_site(recipe.start_urls[0], "Invented Orbit Labs", [HOST])
    watch_id = create_watch(site_id, OWNER, Criteria())
    row = save_recipe(site_id, recipe, RecipeOrigin.HAND)
    assert row["state"] == "proposed", f"a new recipe is {row['state']}, not proposed"
    state.update(site=site_id, watch=watch_id, version=row["version"])


def check_sample() -> None:
    sample = sample_recipe(state["site"], state["version"], fetcher("simple_html"))
    assert sample["jobs"], "the sample found no job"
    problems = sample["summary"]["problems"]
    assert problems == [], f"the sample reports problems: {problems}"
    assert all_vacancies() == [], "the sample wrote to vacancies"
    stored = get_recipe(state["site"], state["version"])
    assert stored["sample"] == sample, "the sample was not stored on the recipe"


def check_approve() -> None:
    decide_recipe(state["site"], state["version"], True, OWNER)
    active = get_active_recipe(state["site"])
    assert active is not None, "the site has no active recipe after approval"
    assert active["version"] == state["version"], f"active version is {active['version']}"


def check_collect_verified() -> None:
    run = get_run(collect_site(state["site"], fetcher("simple_html"), NOW))
    state["first_run"] = run
    assert run["outcome"] == "results", f"outcome is {run['outcome']} ({run['reason']})"
    assert run["completeness"] == "verified", f"completeness is {run['completeness']}"
    assert run["seen_count"] == run["site_count"] == 5, (
        f"seen_count {run['seen_count']}, site_count {run['site_count']}, expected 5 and 5"
    )


def check_held_back() -> None:
    details = sorted(row["detail_state"] for row in site_vacancies(state["site"]))
    assert details == ["full", "full", "full", "full", "incomplete"], f"detail states are {details}"
    result = pull(state["watch"], OWNER, 0)
    assert result is not None, "the owner's own pull found no watch"
    assert len(result.vacancies) == 4, f"a pull sends {len(result.vacancies)} vacancies, expected 4"
    assert result.coverage.incomplete == 1, f"coverage.incomplete is {result.coverage.incomplete}"


def check_counts() -> None:
    # One watch per owner and site, so the `working student` watch belongs to a second owner.
    student = create_watch(state["site"], STUDENT_OWNER, Criteria(role_keywords=["working student"]))
    watches = (("empty", state["watch"], OWNER), ("working student", student, STUDENT_OWNER))
    for label, watch_id, owner in watches:
        result = pull(watch_id, owner, 0)
        assert result is not None, f"the {label} watch was not found"
        counts = result.coverage
        assert counts.matched + counts.held_back == counts.collected, (
            f"{label} watch: matched {counts.matched} + held_back {counts.held_back} "
            f"!= collected {counts.collected}"
        )
        # `collected` counts full and listed_only vacancies: the 4 full ones, not the incomplete one.
        assert counts.collected == 4, f"{label} watch: collected is {counts.collected}, expected 4"
        assert len(result.vacancies) == counts.matched, (
            f"{label} watch: {len(result.vacancies)} sent but matched is {counts.matched}"
        )
        if label == "working student":
            assert 0 < counts.matched < 4, f"working student watch: matched is {counts.matched}"


def check_second_run() -> None:
    first = pull(state["watch"], OWNER, 0)
    assert first is not None and first.cursor > 0, "the first pull gave no cursor"
    run = get_run(collect_site(state["site"], fetcher("simple_html"), NOW + timedelta(hours=6)))
    assert run["outcome"] == "results", f"outcome is {run['outcome']} ({run['reason']})"
    assert run["new_count"] == 0, f"new_count is {run['new_count']}"
    after = pull(state["watch"], OWNER, first.cursor)
    assert after is not None, "the watch was not found after the second run"
    sent = len(after.vacancies)
    assert sent == 0, f"a pull after cursor {first.cursor} returned {sent} vacancies"


def check_repeated_pull() -> None:
    one = pull(state["watch"], OWNER, 0)
    two = pull(state["watch"], OWNER, 0)
    assert one is not None and two is not None, "the watch was not found"
    keys_one = [row["vacancy_key"] for row in one.vacancies]
    keys_two = [row["vacancy_key"] for row in two.vacancies]
    assert keys_one, "the pull returned no vacancy"
    assert keys_one == keys_two, f"two pulls with cursor 0 differ: {keys_one} and {keys_two}"
    assert one.cursor == two.cursor, f"two pulls with cursor 0 end at {one.cursor} and {two.cursor}"


def check_empty_site() -> None:
    site_id, _ = approved_site("empty_site", HOST)
    run = get_run(collect_site(site_id, fetcher("empty_site"), NOW))
    assert run["outcome"] == "successful_empty", f"outcome is {run['outcome']} ({run['reason']})"
    assert site_vacancies(site_id) == [], "the empty site has vacancies"


def check_broken_page() -> None:
    before = all_vacancies()
    pages = fixture_pages("simple_html")
    content_type, body = pages[FIRST_LIST_URL]
    assert '<table id="results">' in body, "the fixture list page lost its anchor"
    pages[FIRST_LIST_URL] = (content_type, body.replace('<table id="results">', "<table>"))
    run = get_run(collect_site(state["site"], RecordedFetcher(pages), NOW + timedelta(hours=12)))
    assert (run["outcome"], run["reason"]) == ("total_failure", "structure_changed"), (
        f"outcome is {run['outcome']} ({run['reason']})"
    )
    assert all_vacancies() == before, "a vacancy changed after a broken page"


def check_shared_engine() -> None:
    site_id, _ = approved_site("simple_json", JSON_HOST)
    run = get_run(collect_site(site_id, fetcher("simple_json"), NOW))
    assert run["outcome"] == "results", f"outcome is {run['outcome']} ({run['reason']})"
    count = len(site_vacancies(site_id))
    assert count == 3, f"the JSON site has {count} vacancies, expected 3"


def check_recipe_has_no_code() -> None:
    data = yaml.safe_load((FIXTURES / "simple_html" / "recipe.yaml").read_text(encoding="utf-8"))
    assert recipe_errors(data) == [], "the fixture recipe itself is refused"
    data["script"] = "import os; os.remove('everything')"
    errors = recipe_errors(data)
    assert errors, "a recipe with an unknown key was accepted"
    assert any("script" in line for line in errors), f"the refusal does not name the key: {errors}"


def check_no_ai_in_collection() -> None:
    llm = run_fresh("import sys, src.collect; print('src.llm' in sys.modules)")
    assert llm == "False", "importing src.collect loads src.llm"
    sdk = run_fresh(
        "import sys, src.collect, src.worker, src.api; "
        "print(any(m == 'google.genai' or m.startswith('google.genai.') for m in sys.modules))"
    )
    assert sdk == "False", "importing src.collect, src.worker and src.api loads google.genai"


def check_other_owner() -> None:
    assert pull(state["watch"], OTHER_OWNER, 0) is None, "another owner's pull returned the watch"


def check_contract() -> None:
    from src.api import app

    written = json.loads(CONTRACT_FILE.read_text(encoding="utf-8"))
    assert written == json.loads(json.dumps(app.openapi())), (
        "docs/openapi.json differs from the code. Run: uv run python -m src.cli export-openapi"
    )


CHECKS: list[tuple[str, Callable[[], None]]] = [
    ("migrations apply to an empty database", check_migrations),
    ("a site, a watch and a recipe can be created", check_create),
    ("a sample finds jobs and writes no vacancy", check_sample),
    ("approval makes the recipe active", check_approve),
    ("a collection gives results, verified", check_collect_verified),
    ("a job with a short description is held back", check_held_back),
    ("counts add up", check_counts),
    ("a second run reports nothing new", check_second_run),
    ("a repeated pull is safe", check_repeated_pull),
    ("an empty site is healthy", check_empty_site),
    ("a broken page is not healthy", check_broken_page),
    ("the engine is shared", check_shared_engine),
    ("a recipe cannot carry code", check_recipe_has_no_code),
    ("collection never loads AI code", check_no_ai_in_collection),
    ("another owner sees nothing", check_other_owner),
    ("the contract file matches the code", check_contract),
]


def run_checks() -> int:
    """Run every check in order and print one line each. Returns how many passed."""
    passed = 0
    for name, check in CHECKS:
        try:
            guard_database_url()
            check()
        except AssertionError as exc:
            print(f"FAIL {name}: {exc}", flush=True)
            continue
        except RefusedDatabase:
            raise
        except Exception as exc:  # reported as a FAIL line, never hidden: the exit code is 1
            print(f"FAIL {name}: {type(exc).__name__}: {exc}", flush=True)
            continue
        print(f"PASS {name}", flush=True)
        passed += 1
    return passed


def main() -> int:
    reset_settings_cache()
    server = get_settings().test_database_url
    name = checked_name(TEST_DB_PREFIX + secrets.token_hex(6))
    address = make_conninfo(server, dbname=name)
    checked_name(database_name(address))
    with psycopg.connect(server, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        os.environ["DATABASE_URL"] = address  # this process and its children only
        reset_settings_cache()
        guard_database_url()
        passed = run_checks()
    finally:
        reset_settings_cache()
        with psycopg.connect(server, autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(checked_name(name)))
            )
            left = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
    if left is not None:
        print(f"FAIL database {name} was not dropped", flush=True)
        return 1
    total = len(CHECKS)
    print(f"{passed} of {total} checks passed (database {name} created and dropped)", flush=True)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
