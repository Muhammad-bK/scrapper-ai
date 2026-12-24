"""A recipe approved on an empty page holds its first jobs until a user approves a sample (T-415).

The fixture `empty_then_jobs` is one address in two states: `pages.json` is the empty page,
`pages_jobs.json` the page with three invented jobs.
"""

import json
from datetime import UTC, datetime, timedelta

from fixture_sites import FIXTURES, fixture_fetcher, fixture_recipe

from src.collect import collect_site
from src.db import connection
from src.delivery import pull
from src.fetch import RecordedFetcher
from src.models import Criteria, RecipeOrigin, TaskKind
from src.recipes import decide_recipe, get_recipe, latest_recipe, save_recipe
from src.runs import get_run
from src.sample import sample_recipe
from src.sites import create_site, create_watch, get_site
from src.tasks import open_task

NAME = "empty_then_jobs"
HOST = "careers.example.test"
OWNER = "owner-1"
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=6)


def _empty() -> RecordedFetcher:
    return fixture_fetcher(NAME)


def _jobs() -> RecordedFetcher:
    directory = FIXTURES / NAME
    entries = json.loads((directory / "pages_jobs.json").read_text("utf-8"))
    return RecordedFetcher(
        {e["url"]: (e["content_type"], (directory / e["file"]).read_text("utf-8")) for e in entries}
    )


def _unproven_site() -> tuple[int, int]:
    """A site whose recipe was sampled and approved while it had no job, with one watch."""
    recipe = fixture_recipe(NAME)
    site_id = create_site(recipe.start_urls[0], "Example Paper Lantern", [HOST])
    save_recipe(site_id, recipe, RecipeOrigin.HAND)
    sample_recipe(site_id, 1, _empty())
    decide_recipe(site_id, 1, True, OWNER)
    watch_id = create_watch(site_id, OWNER, Criteria())
    return site_id, watch_id


def _versions(site_id: int) -> list[tuple[int, str]]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT version, state FROM recipes WHERE site_id = %s ORDER BY version", (site_id,)
        ).fetchall()
    return [(row["version"], row["state"]) for row in rows]


def _vacancies(site_id: int) -> list[dict]:
    with connection() as conn:
        return conn.execute("SELECT * FROM vacancies WHERE site_id = %s", (site_id,)).fetchall()


def test_an_empty_run_goes_on_as_usual(db: str) -> None:
    site_id, _ = _unproven_site()
    assert get_recipe(site_id, 1)["proven"] is False

    run = get_run(collect_site(site_id, _empty(), NOW))

    assert (run["outcome"], run["complete"]) == ("successful_empty", True)
    assert _versions(site_id) == [(1, "active")]


def test_first_jobs_are_held_then_delivered_after_approval(db: str) -> None:
    site_id, watch_id = _unproven_site()
    collect_site(site_id, _empty(), NOW)
    fetcher = _jobs()

    run = get_run(collect_site(site_id, fetcher, LATER))

    assert (run["outcome"], run["reason"], run["complete"]) == ("skipped", "validation_failed", False)
    assert run["seen_count"] == 3
    assert run["detail"] == (
        "Jobs were found by a recipe that was approved on an empty page. A sample waits for approval."
    )
    assert fetcher.requested == [f"https://{HOST}/openings"]  # no job page is read
    assert _vacancies(site_id) == []
    assert _versions(site_id) == [(1, "active"), (2, "proposed")]
    assert latest_recipe(site_id)["origin"] == "hand"
    assert latest_recipe(site_id)["body"] == get_recipe(site_id, 1)["body"]
    assert open_task(site_id, TaskKind.SAMPLE)["payload"] == {"version": 2}
    assert get_site(site_id)["state"] == "awaiting_approval"

    again = get_run(collect_site(site_id, _jobs(), LATER + timedelta(hours=6)))

    assert (again["outcome"], again["reason"]) == ("skipped", "validation_failed")
    assert _versions(site_id) == [(1, "active"), (2, "proposed")]

    sample_recipe(site_id, 2, _jobs())
    decided = decide_recipe(site_id, 2, True, OWNER)

    assert (decided["state"], decided["proven"]) == ("active", True)
    assert _versions(site_id) == [(1, "superseded"), (2, "active")]
    assert get_site(site_id)["state"] == "active"

    delivered = get_run(collect_site(site_id, _jobs(), LATER + timedelta(hours=12)))

    assert delivered["outcome"] == "results"
    rows = _vacancies(site_id)
    assert len(rows) == 3
    assert not any(row["present_at_setup"] for row in rows)
    assert len(pull(watch_id, OWNER, 0).vacancies) == 3


def test_a_rejected_sample_is_not_proposed_again(db: str) -> None:
    site_id, _ = _unproven_site()
    collect_site(site_id, _empty(), NOW)
    collect_site(site_id, _jobs(), LATER)
    decide_recipe(site_id, 2, False, OWNER)

    run = get_run(collect_site(site_id, _jobs(), LATER + timedelta(hours=6)))

    assert (run["outcome"], run["reason"]) == ("skipped", "validation_failed")
    assert _versions(site_id) == [(1, "active"), (2, "rejected")]
    site = get_site(site_id)
    assert site["state"] == "active"
    assert site["state_reason"] == "The sample was rejected. Load a new recipe or start a repair."
    assert _vacancies(site_id) == []


def test_a_restored_unproven_recipe_is_proposed_again(db: str) -> None:
    site_id, _ = _unproven_site()
    save_recipe(site_id, fixture_recipe(NAME), RecipeOrigin.HAND)
    with connection() as conn:  # as a rollback to version 1 leaves it: a later version, superseded
        conn.execute("UPDATE recipes SET state = 'superseded' WHERE site_id = %s AND version = 2", (site_id,))

    collect_site(site_id, _jobs(), NOW)

    assert _versions(site_id) == [(1, "active"), (2, "superseded"), (3, "proposed")]
    assert open_task(site_id, TaskKind.SAMPLE)["payload"] == {"version": 3}
    assert get_site(site_id)["state"] == "awaiting_approval"
