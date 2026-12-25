"""Recipe versions and rollback (ticket T-601, SDD 14; RCP-8). Pages come from the `simple_html` site."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from src.api import app
from src.cli import main
from src.collect import collect_site
from src.config import reset_settings_cache
from src.db import connection
from src.models import Criteria, RecipeOrigin, SiteState
from src.recipes import decide_recipe, list_recipes, rollback_recipe, save_recipe
from src.sites import create_site, create_watch, get_site, set_site_state
from src.tasks import get_task, open_task
from tests.fixture_sites import fixture_fetcher, fixture_recipe

OWNER = "u1"
TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", TOKEN)
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "false")
    reset_settings_cache()
    with TestClient(app) as test_client:
        yield test_client
    reset_settings_cache()


@pytest.fixture
def site_id(client: TestClient) -> int:
    """A collected site: version 1 was approved, then version 2."""
    recipe = fixture_recipe("simple_html")
    site_id = create_site(recipe.start_urls[0], "Example", [])
    create_watch(site_id, OWNER, Criteria())
    for version in (1, 2):
        save_recipe(site_id, recipe, RecipeOrigin.HAND)
        decide_recipe(site_id, version, True, OWNER)
    collect_site(site_id, fixture_fetcher("simple_html"))
    return site_id


def _rollback(client: TestClient, site_id: int, version: int, owner_id: str = OWNER):
    return client.post(
        f"/v1/sites/{site_id}/recipes/{version}/rollback", json={"owner_id": owner_id}, headers=AUTH
    )


def _list(client: TestClient, site_id: int, owner_id: str = OWNER):
    return client.get(f"/v1/sites/{site_id}/recipes", params={"owner_id": owner_id}, headers=AUTH)


def _states(site_id: int) -> dict[int, str]:
    return {row["version"]: row["state"] for row in list_recipes(site_id)}


def _vacancies() -> list[dict]:
    with connection() as conn:
        return conn.execute("SELECT * FROM vacancies ORDER BY id").fetchall()


def test_the_list_shows_every_version_newest_first_without_bodies(client: TestClient, site_id: int) -> None:
    assert all(not {"body", "sample", "validation"} & set(row) for row in list_recipes(site_id))

    response = _list(client, site_id)

    assert response.status_code == 200
    recipes = response.json()["recipes"]
    assert [(row["version"], row["state"]) for row in recipes] == [(2, "active"), (1, "superseded")]
    assert all(
        set(row) == {"version", "state", "origin", "proven", "created_at", "decided_at"} for row in recipes
    )


def test_rolling_back_restores_the_earlier_version(client: TestClient, site_id: int) -> None:
    before = _vacancies()

    response = _rollback(client, site_id, 1)

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["version"], body["state"], body["site_state"]) == (1, "active", "active")
    task = get_task(body["task_id"])
    assert (task["kind"], task["state"], task["site_id"]) == ("collect", "queued", site_id)
    assert _states(site_id) == {1: "active", 2: "superseded"}
    assert before and _vacancies() == before


def test_a_failing_site_is_active_again_after_a_rollback(client: TestClient, site_id: int) -> None:
    set_site_state(site_id, SiteState.NEEDS_ATTENTION)
    with connection() as conn:
        conn.execute(
            "UPDATE sites SET consecutive_failures = 3, next_run_at = NULL WHERE id = %s", (site_id,)
        )

    assert _rollback(client, site_id, 1).status_code == 200

    site = get_site(site_id)
    assert (site["state"], site["consecutive_failures"]) == (SiteState.ACTIVE, 0)
    assert site["next_run_at"] is not None


def test_rolling_back_twice_never_leaves_two_live_versions(client: TestClient, site_id: int) -> None:
    for version in (1, 2):
        assert _rollback(client, site_id, version).status_code == 200
        states = _states(site_id)
        assert states[version] == "active"
        assert list(states.values()).count("active") == 1
    assert open_task(site_id, "collect") is not None


def test_only_a_version_that_was_live_before_can_be_restored(client: TestClient, site_id: int) -> None:
    recipe = fixture_recipe("simple_html")
    save_recipe(site_id, recipe, RecipeOrigin.HAND)
    decide_recipe(site_id, 3, False, OWNER)
    save_recipe(site_id, recipe, RecipeOrigin.HAND)  # version 4 stays proposed
    before = _states(site_id)

    for version in (3, 4, 2):  # rejected, proposed, active
        response = _rollback(client, site_id, version)
        assert response.status_code == 409, f"{version}: {response.text}"
        assert response.json()["error"] == "conflict"
    assert _rollback(client, site_id, 99).status_code == 404
    with pytest.raises(ValueError, match="recipe not found"):
        rollback_recipe(site_id, 99, OWNER)
    assert _states(site_id) == before


def test_another_owner_gets_404_on_both_routes(client: TestClient, site_id: int) -> None:
    assert _list(client, site_id, "u2").status_code == 404
    assert _rollback(client, site_id, 1, "u2").status_code == 404
    assert _states(site_id) == {1: "superseded", 2: "active"}


def test_the_command_prints_the_new_live_version(
    site_id: int, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["rollback", "--site", str(site_id), "--version", "1", "--owner", OWNER]

    assert main(argv) == 0
    assert capsys.readouterr().out.strip() == "recipe version 1 is active"
    assert main(argv) == 1  # it is the live one now
    assert "only a version that was live before" in capsys.readouterr().err
