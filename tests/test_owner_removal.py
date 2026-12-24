"""Removing everything held for one owner (ticket T-510, PRV-1, PRV-2, SDD 13.4)."""

from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from psycopg import sql

from src.api import app
from src.budget import create_attempt
from src.collect import collect_site
from src.config import reset_settings_cache
from src.db import connection
from src.models import AttemptKind, Criteria, RecipeOrigin
from src.recipes import decide_recipe, save_recipe
from src.sites import create_site, create_watch, get_site
from tests.fixture_sites import fixture_fetcher, fixture_recipe

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
# A rare owner id, so that finding it anywhere in the database means it was left behind.
U1 = "zz-owner-marker-7f3a9c"
ZEROS = {"watches_deleted": 0, "attempts_cleared": 0, "recipes_cleared": 0, "sites_retired": 0}


@pytest.fixture
def client(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", TOKEN)
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "false")
    reset_settings_cache()
    with TestClient(app) as test_client:
        yield test_client


def _site(name: str) -> int:
    """An active site on the `name` fixture, approved by U1 and collected once."""
    fixture = fixture_recipe(name)
    site_id = create_site(fixture.start_urls[0], "Example", [])
    row = save_recipe(site_id, fixture, RecipeOrigin.HAND)
    decide_recipe(site_id, row["version"], True, U1)
    return site_id


@pytest.fixture
def sites(client: TestClient) -> tuple[int, int, int]:
    """(a site only U1 watches, one U1 and u2 share, u2's watch on the shared one)."""
    own, shared = _site("simple_html"), _site("simple_json")
    create_watch(own, U1, Criteria(role_keywords=["engineer"]))
    create_watch(shared, U1, Criteria())
    theirs = create_watch(shared, "u2", Criteria())
    collect_site(shared, fixture_fetcher("simple_json"))
    create_attempt(own, AttemptKind.SETUP, Decimal("0.10"), U1, "the jobs are under the second tab")
    return own, shared, theirs


def _remove(client: TestClient, owner_id: str = U1):
    return client.delete(f"/v1/owners/{owner_id}", headers=AUTH)


def _sql(query: str, *values: object) -> list[dict]:
    with connection() as conn:
        return conn.execute(query, values).fetchall()


def _places_holding(marker: str) -> list[str]:
    """Every table.column whose value, read as text, contains the marker."""
    columns = _sql(
        "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public'"
    )
    found = []
    with connection() as conn:
        for column in columns:
            query = sql.SQL("SELECT 1 FROM {} WHERE strpos({}::text, %s) > 0 LIMIT 1").format(
                sql.Identifier(column["table_name"]), sql.Identifier(column["column_name"])
            )
            if conn.execute(query, (marker,)).fetchone():
                found.append(f"{column['table_name']}.{column['column_name']}")
    return sorted(found)


def test_removing_an_owner_clears_everything_and_keeps_the_rest(
    client: TestClient, sites: tuple[int, int, int]
) -> None:
    own, shared, theirs = sites
    shared_before = get_site(shared)
    kept = "SELECT (SELECT count(*) FROM recipes) AS recipes, (SELECT count(*) FROM vacancies) AS jobs"
    counts_before = _sql(kept)

    response = _remove(client)

    assert response.status_code == 200
    assert response.json() == {
        "watches_deleted": 2,
        "attempts_cleared": 1,
        "recipes_cleared": 2,
        "sites_retired": 1,
    }
    assert _sql("SELECT owner_id FROM watches") == [{"owner_id": "u2"}]
    assert get_site(own)["state"] == "retired"
    shared_after = get_site(shared)
    # The next run may move by the moment between the run's two clocks; it is refreshed, not rescheduled.
    moved = shared_after["next_run_at"] - shared_before["next_run_at"]
    assert abs(moved) < timedelta(seconds=5)
    ignored = {"updated_at": None, "next_run_at": None}
    assert {**shared_after, **ignored} == {**shared_before, **ignored}
    url = f"/v1/watches/{theirs}/vacancies"
    pulled = client.get(url, params={"owner_id": "u2"}, headers=AUTH)
    assert pulled.status_code == 200 and pulled.json()["vacancies"]
    assert _sql("SELECT hint, requested_by FROM ai_attempts") == [{"hint": None, "requested_by": "removed"}]
    assert _sql("SELECT DISTINCT decided_by FROM recipes") == [{"decided_by": "removed"}]
    assert _sql(kept) == counts_before

    again = _remove(client)
    assert (again.status_code, again.json()) == (200, ZEROS)


def test_an_unknown_owner_gets_zeros(client: TestClient, sites: tuple[int, int, int]) -> None:
    response = _remove(client, "nobody")
    assert (response.status_code, response.json()) == (200, ZEROS)


def test_the_word_removed_as_an_owner_touches_no_cleared_row(
    client: TestClient, sites: tuple[int, int, int]
) -> None:
    _remove(client)
    assert _remove(client, "removed").json() == ZEROS


@pytest.mark.parametrize("owner_id", ["owner id!", "x" * 65])
def test_a_bad_owner_id_is_400(client: TestClient, owner_id: str) -> None:
    response = _remove(client, owner_id)
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"


def test_the_route_needs_the_token(client: TestClient, sites: tuple[int, int, int]) -> None:
    assert client.delete(f"/v1/owners/{U1}").status_code == 401
    assert len(_sql("SELECT 1 FROM watches WHERE owner_id = %s", U1)) == 2


def test_no_owner_id_is_left_anywhere(client: TestClient, sites: tuple[int, int, int]) -> None:
    assert _places_holding(U1) == ["ai_attempts.requested_by", "recipes.decided_by", "watches.owner_id"]
    assert _remove(client).status_code == 200
    assert _places_holding(U1) == []


def test_no_new_place_holds_owner_ids(db: str) -> None:
    rows = _sql(
        "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public'"
        " AND column_name IN ('owner_id', 'requested_by', 'decided_by')"
    )
    assert sorted(f"{row['table_name']}.{row['column_name']}" for row in rows) == [
        "ai_attempts.requested_by",
        "recipes.decided_by",
        "watches.owner_id",
    ], "a new column holds owner ids: extend remove_owner"
