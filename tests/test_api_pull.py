"""Pulling a watch's vacancies through the API (ticket T-303, SDD 9.3 and 10.2)."""

from collections.abc import Iterator

import pytest
import yaml
from fastapi.testclient import TestClient

from src.api import app
from src.collect import collect_site
from src.config import reset_settings_cache
from src.models import Criteria, RecipeOrigin
from src.recipe_io import parse_recipe
from src.recipes import decide_recipe, save_recipe
from src.sites import create_site, create_watch
from tests.fixture_sites import FIXTURES, fixture_fetcher

HOST = "careers.example.test"
TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NOT_FOUND = {"error": "not_found", "message": "Not found.", "details": []}

# The keys of the vacancy example in SDD 10.2, in its order.
SDD_KEYS = [
    "site_id", "vacancy_key", "key_strength", "event", "status", "title", "url", "canonical_url",
    "company", "location", "description", "posting_id", "posted_at", "source_updated_at", "closes_at",
    "employment_type", "work_arrangement", "department", "pay", "language", "first_seen", "last_seen",
    "present_at_setup", "changed_fields", "recipe_version",
]  # fmt: skip


@pytest.fixture
def client(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", TOKEN)
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "false")
    reset_settings_cache()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def site_id(client: TestClient) -> int:
    """The `simple_html` site, collected once."""
    site = create_site(f"https://{HOST}/jobs", "Example", [HOST])
    body = yaml.safe_load((FIXTURES / "simple_html" / "recipe.yaml").read_text("utf-8"))
    row = save_recipe(site, parse_recipe(body), RecipeOrigin.HAND)
    decide_recipe(site, row["version"], True, "u1")
    collect_site(site, fixture_fetcher("simple_html"))
    return site


@pytest.fixture
def watch_id(site_id: int) -> int:
    return create_watch(site_id, "u1", Criteria())


def _pull(client: TestClient, watch_id: int, owner_id: str = "u1", **query: object):
    return client.get(
        f"/v1/watches/{watch_id}/vacancies", params={"owner_id": owner_id, **query}, headers=AUTH
    )


def test_a_pull_from_zero_returns_the_full_vacancies_and_coverage(
    client: TestClient, site_id: int, watch_id: int
) -> None:
    response = _pull(client, watch_id)
    assert response.status_code == 200
    body = response.json()
    assert list(body) == ["cursor", "has_more", "vacancies", "coverage", "last_run"]
    assert body["has_more"] is False
    assert body["coverage"] == {"collected": 4, "matched": 4, "held_back": 0, "incomplete": 1}
    assert len(body["vacancies"]) == 4
    for vacancy in body["vacancies"]:
        assert list(vacancy) == SDD_KEYS
        assert vacancy["site_id"] == site_id
        assert vacancy["event"] == "new"
        assert vacancy["first_seen"].endswith("Z")
    assert body["last_run"]["outcome"] == "results"
    assert body["last_run"]["finished_at"].endswith("Z")
    assert "u1" not in response.text


def test_pulling_with_the_returned_cursor_returns_nothing_more(client: TestClient, watch_id: int) -> None:
    cursor = _pull(client, watch_id).json()["cursor"]
    body = _pull(client, watch_id, cursor=cursor).json()
    assert body["vacancies"] == []
    assert body["cursor"] == cursor
    assert body["has_more"] is False


def test_a_limit_says_there_is_more(client: TestClient, watch_id: int) -> None:
    response = _pull(client, watch_id, limit=2)
    assert response.status_code == 200
    assert response.json()["has_more"] is True
    assert len(response.json()["vacancies"]) <= 2


def test_the_highest_limit_is_accepted(client: TestClient, watch_id: int) -> None:
    assert _pull(client, watch_id, limit=500).status_code == 200


@pytest.mark.parametrize(
    "query", [{"limit": 0}, {"limit": 501}, {"cursor": -1}, {"cursor": "abc"}, {"owner_id": "bad id!"}]
)
def test_a_value_outside_the_rules_is_400(client: TestClient, watch_id: int, query: dict) -> None:
    response = _pull(client, watch_id, **query)
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"


def test_a_missing_owner_id_is_400(client: TestClient, watch_id: int) -> None:
    response = client.get(f"/v1/watches/{watch_id}/vacancies", headers=AUTH)
    assert response.status_code == 400


def test_another_owner_gets_the_same_404_as_for_nothing(client: TestClient, watch_id: int) -> None:
    for response in (_pull(client, watch_id, owner_id="u2"), _pull(client, 9999)):
        assert response.status_code == 404
        assert response.json() == NOT_FOUND


def test_criteria_hold_vacancies_back(client: TestClient, site_id: int) -> None:
    watch = create_watch(site_id, "u1", Criteria(role_keywords=["working student"]))
    response = _pull(client, watch)
    body = response.json()
    counts = body["coverage"]
    assert len(body["vacancies"]) == 2
    assert counts["matched"] == 2
    assert counts["matched"] + counts["held_back"] == counts["collected"]
    assert "role_keywords" not in response.text


def test_the_route_needs_the_token(client: TestClient, watch_id: int) -> None:
    response = client.get(f"/v1/watches/{watch_id}/vacancies", params={"owner_id": "u1"})
    assert response.status_code == 401
