"""Changing, pausing and removing a watch (ticket T-509, SDD 10.1 and 13.4)."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from src.api import app
from src.collect import collect_site
from src.config import reset_settings_cache
from src.db import connection
from src.models import Criteria, RecipeOrigin, SiteState
from src.recipes import decide_recipe, save_recipe
from src.scheduler import due_sites, site_interval
from src.sites import create_site, create_watch, get_site, get_watch, set_site_state
from tests.fixture_sites import fixture_fetcher, fixture_recipe

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NOT_FOUND = {"error": "not_found", "message": "Not found.", "details": []}
DEFAULT = 21600


@pytest.fixture
def client(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", TOKEN)
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "false")
    reset_settings_cache()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def site(client: TestClient) -> int:
    """One active site on the `simple_html` fixture, collected once."""
    fixture = fixture_recipe("simple_html")
    site_id = create_site(fixture.start_urls[0], "Example", ["careers.example.test"])
    row = save_recipe(site_id, fixture, RecipeOrigin.HAND)
    decide_recipe(site_id, row["version"], True, "u1")
    collect_site(site_id, fixture_fetcher("simple_html"))
    return site_id


@pytest.fixture
def w1(site: int) -> int:
    return create_watch(site, "u1", Criteria())


@pytest.fixture
def w2(site: int, w1: int) -> int:
    return create_watch(site, "u2", Criteria())


def _patch(client: TestClient, watch_id: int, owner_id: str = "u1", **body: object):
    return client.patch(f"/v1/watches/{watch_id}", json={"owner_id": owner_id, **body}, headers=AUTH)


def _delete(client: TestClient, watch_id: int, owner_id: str = "u1"):
    return client.delete(f"/v1/watches/{watch_id}", params={"owner_id": owner_id}, headers=AUTH)


def _ok(response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()


def _pull(client: TestClient, watch_id: int, owner_id: str = "u1") -> dict:
    url = f"/v1/watches/{watch_id}/vacancies"
    return _ok(client.get(url, params={"owner_id": owner_id, "cursor": 0}, headers=AUTH))


def _sql(query: str, *values: object) -> list[dict]:
    with connection() as conn:
        cursor = conn.execute(query, values)
        return cursor.fetchall() if cursor.description else []


def test_changing_criteria_resets_the_cursor_and_the_next_pull_uses_them(
    client: TestClient, site: int, w1: int, w2: int
) -> None:
    assert len(_pull(client, w1)["vacancies"]) == 4
    body = _ok(_patch(client, w1, criteria={"role_keywords": ["working student"]}))
    assert body == {
        "watch_id": w1,
        "site_id": site,
        "status": "active",
        "criteria": Criteria(role_keywords=["working student"]).model_dump(),
        "interval_seconds": None,
        "site_state": "active",
        "site_interval_seconds": DEFAULT,
        "cursor_reset": True,
    }
    assert len(_pull(client, w1)["vacancies"]) == 2
    assert len(_pull(client, w2, "u2")["vacancies"]) == 4


def test_the_same_criteria_or_only_an_interval_do_not_reset_the_cursor(
    client: TestClient, w1: int
) -> None:
    assert _ok(_patch(client, w1, criteria={}))["cursor_reset"] is False
    body = _ok(_patch(client, w1, interval_seconds=7200))
    assert body["cursor_reset"] is False
    assert body["interval_seconds"] == 7200


def test_values_that_are_not_given_stay(client: TestClient, w1: int) -> None:
    _ok(_patch(client, w1, criteria={"locations": ["Berlin"]}, interval_seconds=7200, status="paused"))
    body = _ok(_patch(client, w1))
    assert body["criteria"]["locations"] == ["Berlin"]
    assert (body["interval_seconds"], body["status"], body["cursor_reset"]) == (7200, "paused", False)


def test_the_shortest_wish_wins_and_clearing_it_restores_the_default(
    client: TestClient, site: int, w1: int, w2: int
) -> None:
    assert _ok(_patch(client, w1, interval_seconds=7200))["site_interval_seconds"] == 7200
    assert get_site(site)["interval_seconds"] == site_interval(site) == 7200
    body = _ok(_patch(client, w1, clear_interval=True))
    assert (body["interval_seconds"], body["site_interval_seconds"]) == (None, DEFAULT)
    assert get_site(site)["interval_seconds"] == site_interval(site) == DEFAULT


def test_clear_interval_wins_over_a_given_interval(client: TestClient, w1: int) -> None:
    body = _ok(_patch(client, w1, interval_seconds=7200, clear_interval=True))
    assert body["interval_seconds"] is None


@pytest.mark.parametrize(
    "body",
    [
        {"interval_seconds": 60},
        {"interval_seconds": 604801},
        {"criteria": {"salary": 1}},
        {"status": "removed"},
        {"site_id": 1},
    ],
)
def test_a_value_outside_the_rules_is_400_and_changes_nothing(
    client: TestClient, w1: int, body: dict
) -> None:
    before = get_watch(w1)
    response = _patch(client, w1, **body)
    assert response.status_code == 400
    assert set(response.json()) == {"error", "message", "details"}
    assert response.json()["error"] == "invalid_request"
    assert get_watch(w1) == before


def test_pausing_and_resuming(client: TestClient, site: int, w1: int, w2: int) -> None:
    _sql("UPDATE sites SET next_run_at = now() - interval '1 minute' WHERE id = %s", site)
    assert _ok(_patch(client, w1, status="paused"))["site_state"] == "active"
    assert site in due_sites(datetime.now(UTC))
    assert _ok(_patch(client, w2, "u2", status="paused"))["site_state"] == "paused"
    assert site not in due_sites(datetime.now(UTC))
    assert len(_pull(client, w1)["vacancies"]) == 4  # a paused watch is still pulled
    assert _ok(_patch(client, w1, status="active"))["site_state"] == "active"
    assert site in due_sites(datetime.now(UTC))


def test_a_needs_attention_site_pauses_and_a_resume_without_a_recipe_registers(
    client: TestClient, site: int, w1: int
) -> None:
    set_site_state(site, SiteState.NEEDS_ATTENTION, "It fails.")
    assert _ok(_patch(client, w1, status="paused"))["site_state"] == "paused"
    assert get_site(site)["state_reason"] is None
    _sql("UPDATE recipes SET state = 'superseded' WHERE site_id = %s", site)
    assert _ok(_patch(client, w1, status="active"))["site_state"] == "registered"


def test_other_states_are_left_alone(client: TestClient, site: int, w1: int) -> None:
    set_site_state(site, SiteState.UNSUPPORTED, "Needs a login.")
    for status in ("paused", "active"):
        assert _ok(_patch(client, w1, status=status))["site_state"] == "unsupported"
    assert get_site(site)["state_reason"] == "Needs a login."


def test_deleting_a_watch_removes_its_row_and_criteria_only(
    client: TestClient, site: int, w1: int, w2: int
) -> None:
    other = get_watch(w2)
    response = _delete(client, w1)
    assert (response.status_code, response.content) == (204, b"")
    assert _sql("SELECT * FROM watches WHERE site_id = %s", site) == [other]
    assert get_site(site)["state"] == "active"
    again = _delete(client, w1)
    assert (again.status_code, again.json()) == (404, NOT_FOUND)


def test_deleting_the_last_watch_retires_the_site_and_keeps_its_data(
    client: TestClient, site: int, w1: int
) -> None:
    count = (
        "SELECT (SELECT count(*) FROM vacancies WHERE site_id = %s) AS vacancies,"
        " (SELECT count(*) FROM recipes WHERE site_id = %s) AS recipes"
    )
    before = _sql(count, site, site)
    assert before[0]["vacancies"] > 0 and before[0]["recipes"] == 1
    assert _delete(client, w1).status_code == 204
    assert get_site(site)["state"] == "retired"
    assert _sql(count, site, site) == before


@pytest.mark.parametrize("owner", ["u2", "stranger"])
def test_a_watch_that_is_not_yours_looks_exactly_like_no_watch(
    client: TestClient, site: int, w1: int, w2: int, owner: str
) -> None:
    before = (get_watch(w1), get_site(site))
    change = {"criteria": {"locations": ["x"]}, "status": "paused", "interval_seconds": 3600}
    for theirs, missing in (
        (_patch(client, w1, owner, **change), _patch(client, 999999, owner, **change)),
        (_patch(client, w1, owner), _patch(client, 999999, owner)),
        (_delete(client, w1, owner), _delete(client, 999999, owner)),
    ):
        assert theirs.status_code == missing.status_code == 404
        assert theirs.json() == NOT_FOUND
        assert theirs.content == missing.content
        assert theirs.headers == missing.headers
    assert (get_watch(w1), get_site(site)) == before


def test_the_routes_need_the_token(client: TestClient, w1: int) -> None:
    assert client.patch(f"/v1/watches/{w1}", json={"owner_id": "u1"}).status_code == 401
    assert client.delete(f"/v1/watches/{w1}", params={"owner_id": "u1"}).status_code == 401
    assert get_watch(w1) is not None


@pytest.mark.parametrize("params", [{}, {"owner_id": "bad id!"}])
def test_delete_without_a_good_owner_id_is_400(client: TestClient, w1: int, params: dict) -> None:
    assert client.delete(f"/v1/watches/{w1}", params=params, headers=AUTH).status_code == 400


def _last_finish(site_id: int, ago: timedelta, next_in: timedelta) -> datetime:
    finished = datetime.now(UTC) - ago
    _sql("UPDATE runs SET finished_at = %s WHERE site_id = %s", finished, site_id)
    _sql("UPDATE sites SET next_run_at = %s WHERE id = %s", datetime.now(UTC) + next_in, site_id)
    return finished


def test_a_shorter_interval_pulls_the_next_run_earlier(client: TestClient, site: int, w1: int) -> None:
    finished = _last_finish(site, timedelta(minutes=10), timedelta(hours=5))
    _ok(_patch(client, w1, interval_seconds=7200))
    assert get_site(site)["next_run_at"] == finished + timedelta(hours=2)


def test_the_next_run_is_never_moved_into_the_past(client: TestClient, site: int, w1: int) -> None:
    _last_finish(site, timedelta(hours=3), timedelta(hours=3))
    before = datetime.now(UTC) - timedelta(seconds=5)  # the database clock may differ a little
    _ok(_patch(client, w1, interval_seconds=3600))
    assert before <= get_site(site)["next_run_at"] <= datetime.now(UTC) + timedelta(seconds=5)


def test_a_longer_interval_and_a_needs_attention_site_keep_their_next_run(
    client: TestClient, site: int, w1: int
) -> None:
    _last_finish(site, timedelta(minutes=10), timedelta(hours=5))
    planned = get_site(site)["next_run_at"]
    _ok(_patch(client, w1, interval_seconds=604800))
    assert get_site(site)["next_run_at"] == planned
    set_site_state(site, SiteState.NEEDS_ATTENTION)
    _ok(_patch(client, w1, interval_seconds=3600))
    assert get_site(site)["next_run_at"] == planned
