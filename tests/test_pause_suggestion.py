"""Noticing a watch that has brought no matching job for a long time (ticket T-513, COL-10, SDD 13.6)."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from src.api import app
from src.collect import collect_site
from src.config import reset_settings_cache
from src.db import connection
from src.models import Criteria, RecipeOrigin
from src.recipes import decide_recipe, save_recipe
from src.sites import QUIET_DAYS, create_site, create_watch, get_watch, suggest_pause
from tests.fixture_sites import fixture_fetcher, fixture_recipe

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


@pytest.fixture
def client(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", TOKEN)
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "false")
    reset_settings_cache()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def watch(client: TestClient) -> int:
    """u1's watch on a collected `simple_html` site."""
    fixture = fixture_recipe("simple_html")
    site_id = create_site(fixture.start_urls[0], "Example", ["careers.example.test"])
    row = save_recipe(site_id, fixture, RecipeOrigin.HAND)
    decide_recipe(site_id, row["version"], True, "u1")
    watch_id = create_watch(site_id, "u1", Criteria())
    collect_site(site_id, fixture_fetcher("simple_html"))
    return watch_id


def _pull(client: TestClient, watch_id: int, cursor: int = 0, owner_id: str = "u1"):
    url = f"/v1/watches/{watch_id}/vacancies"
    return client.get(url, params={"owner_id": owner_id, "cursor": cursor}, headers=AUTH)


def _execute(query: str) -> None:
    with connection() as conn:
        conn.execute(query)


def test_a_pull_with_a_new_vacancy_records_the_match(client: TestClient, watch: int) -> None:
    assert get_watch(watch)["last_match_at"] is None
    before = datetime.now(UTC)
    first = _pull(client, watch)
    assert first.status_code == 200
    assert "new" in {vacancy["event"] for vacancy in first.json()["vacancies"]}
    assert before <= get_watch(watch)["last_match_at"] <= datetime.now(UTC)
    # Recording changes nothing in the answer.
    assert _pull(client, watch).json() == first.json()


def test_an_empty_pull_records_nothing(client: TestClient, watch: int) -> None:
    cursor = _pull(client, watch).json()["cursor"]
    _execute("UPDATE watches SET last_match_at = NULL")
    assert _pull(client, watch, cursor).json()["vacancies"] == []
    assert get_watch(watch)["last_match_at"] is None


@pytest.mark.parametrize(
    "change, event",
    [("last_event = 'changed'", "changed"), ("status = 'closed', last_event = 'closed'", "closed")],
)
def test_only_changed_or_closed_events_record_nothing(
    client: TestClient, watch: int, change: str, event: str
) -> None:
    _execute(f"UPDATE vacancies SET {change}")
    vacancies = _pull(client, watch).json()["vacancies"]
    assert {vacancy["event"] for vacancy in vacancies} == {event}
    assert get_watch(watch)["last_match_at"] is None


def test_another_owners_pull_records_nothing(client: TestClient, watch: int) -> None:
    assert _pull(client, watch, owner_id="u2").status_code == 404
    assert get_watch(watch)["last_match_at"] is None


@pytest.mark.parametrize(
    "status, created_days, match_days, expected",
    [
        ("active", 61, None, True),
        ("active", 61, 10, False),
        ("active", 61, 61, True),
        ("active", 10, None, False),
        ("active", QUIET_DAYS, QUIET_DAYS, True),
        ("paused", 61, None, False),
    ],
)
def test_suggest_pause(status: str, created_days: int, match_days: int | None, expected: bool) -> None:
    watch = {
        "status": status,
        "created_at": NOW - timedelta(days=created_days),
        "last_match_at": None if match_days is None else NOW - timedelta(days=match_days),
    }
    assert suggest_pause(watch, NOW) is expected
