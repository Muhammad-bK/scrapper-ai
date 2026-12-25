"""The health of each watched site, through `src.status` and the API (ticket T-604, SDD 15; OPS-3, REL-2)."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from src.api import app
from src.budget import create_attempt, reserve, settle
from src.collect import collect_site
from src.config import reset_settings_cache
from src.db import connection
from src.models import (
    AttemptKind,
    Criteria,
    Outcome,
    Reason,
    RecipeOrigin,
    RunKind,
    SiteState,
)
from src.recipes import decide_recipe, save_recipe
from src.runs import RunCounts, RunDecision, finish_run, start_run
from src.sites import create_site, create_watch, record_site_result, set_stop_all
from src.status import is_overdue, owner_sites, site_status
from tests.fixture_sites import fixture_fetcher, fixture_recipe

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NOT_FOUND = {"error": "not_found", "message": "Not found.", "details": []}
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)


@pytest.fixture
def client(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", TOKEN)
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "false")
    reset_settings_cache()
    with TestClient(app) as test_client:
        yield test_client
    reset_settings_cache()


def _active_site() -> int:
    """An active `simple_html` site watched by u1, with one good collection run."""
    recipe = fixture_recipe("simple_html")
    site_id = create_site(recipe.start_urls[0], "Example", [])
    create_watch(site_id, "u1", Criteria())
    row = save_recipe(site_id, recipe, RecipeOrigin.HAND)
    decide_recipe(site_id, row["version"], True, "u1")
    collect_site(site_id, fixture_fetcher("simple_html"))
    return site_id


def _named_site(name: str, owner_id: str) -> int:
    site_id = create_site(f"https://{name.lower()}.example.test/jobs", name, [])
    create_watch(site_id, owner_id, Criteria())
    return site_id


def _execute(query: str, *params: object) -> None:
    with connection() as conn:
        conn.execute(query, params)


def _get(client: TestClient, path: str, owner_id: str = "u1", **params: object):
    return client.get(path, params={"owner_id": owner_id, **params}, headers=AUTH)


def _status(client: TestClient, site_id: int, owner_id: str = "u1") -> dict:
    response = _get(client, f"/v1/sites/{site_id}", owner_id)
    assert response.status_code == 200, response.text
    return response.json()


def test_a_fresh_active_site_with_one_good_run(client: TestClient) -> None:
    status = _status(client, _active_site())
    assert status["state"] == "active"
    assert status["state_reason"] is None
    assert status["last_run"]["outcome"] == "results"
    assert status["last_run"]["new_count"] > 0
    assert status["last_success_at"] is not None
    assert status["next_run_at"] is not None
    assert status["overdue"] is False
    assert status["stopped"] is False
    assert status["consecutive_failures"] == 0
    assert status["active_recipe_version"] == 1
    assert status["pending_recipe_version"] is None


@pytest.mark.parametrize(
    "change, expected",
    [
        ({}, True),
        ({"state": SiteState.NEEDS_ATTENTION}, True),
        ({"next_run_at": NOW - HOUR / 2}, False),
        ({"next_run_at": NOW - HOUR}, False),  # exactly one interval is not yet "more than"
        ({"next_run_at": None}, False),
        ({"state": SiteState.PAUSED}, False),
        ({"stopped": True}, False),
    ],
)
def test_is_overdue(change: dict, expected: bool) -> None:
    site = {
        "state": SiteState.ACTIVE,
        "stopped": False,
        "interval_seconds": 3600,
        "next_run_at": NOW - 3 * HOUR,
        **change,
    }
    assert is_overdue(site, NOW) is expected


def test_a_stuck_scheduler_shows_as_overdue_unless_all_collection_is_stopped(client: TestClient) -> None:
    site_id = _active_site()
    _execute("UPDATE sites SET next_run_at = now() - interval '3 days'")
    assert _status(client, site_id)["overdue"] is True
    set_stop_all(True)
    assert _status(client, site_id)["overdue"] is False


def test_a_site_that_needs_attention(client: TestClient) -> None:
    site_id = _active_site()
    failed = RunDecision(
        outcome=Outcome.TOTAL_FAILURE, reason=Reason.BLOCKED, complete=False, completeness=None
    )
    for _ in range(3):
        run_id = start_run(site_id, None, RunKind.COLLECT)
        finish_run(run_id, failed, RunCounts())
        record_site_result(site_id, run_id, failed.outcome, failed.reason, datetime.now(UTC))
    status = _status(client, site_id)
    assert status["state"] == "needs_attention"
    assert "blocked" in status["state_reason"]
    assert status["consecutive_failures"] == 3
    assert (status["last_run"]["run_id"], status["last_run"]["outcome"]) == (run_id, "total_failure")


def test_an_unsupported_site_gives_its_reason(client: TestClient) -> None:
    site_id = _named_site("Alpha", "u1")
    _execute("UPDATE sites SET state = 'unsupported', state_reason = 'The page needs a browser.'")
    status = _status(client, site_id)
    assert (status["state"], status["state_reason"]) == ("unsupported", "The page needs a browser.")
    assert status["last_run"] is None
    assert status["active_recipe_version"] is None


def test_the_last_run_is_the_latest_finished_collection(client: TestClient) -> None:
    site_id = _active_site()
    last = _status(client, site_id)["last_run"]
    start_run(site_id, None, RunKind.COLLECT)  # not finished
    sample = start_run(site_id, None, RunKind.SAMPLE)
    done = RunDecision(outcome=Outcome.SKIPPED, reason=Reason.NONE, complete=False, completeness=None)
    finish_run(sample, done, RunCounts())
    assert _status(client, site_id)["last_run"] == last


def test_a_proposed_version_is_pending(client: TestClient) -> None:
    site_id = _active_site()
    save_recipe(site_id, fixture_recipe("simple_html"), RecipeOrigin.HAND)
    status = _status(client, site_id)
    assert (status["active_recipe_version"], status["pending_recipe_version"]) == (1, 2)


def test_open_vacancies_counts_open_ones_only(client: TestClient) -> None:
    site_id = _active_site()
    before = _status(client, site_id)["open_vacancies"]
    assert before > 1
    _execute("UPDATE vacancies SET status = 'closed' WHERE id = (SELECT min(id) FROM vacancies)")
    assert _status(client, site_id)["open_vacancies"] == before - 1


def test_ai_spend_of_this_month(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PRICE_INPUT_USD_PER_MTOK", "1")
    monkeypatch.setenv("LLM_PRICE_OUTPUT_USD_PER_MTOK", "2")
    monkeypatch.setenv("AI_CAP_ATTEMPT_USD", "1")
    reset_settings_cache()
    site_id = _named_site("Alpha", "u1")
    attempt_id = create_attempt(site_id, AttemptKind.SETUP, Decimal("0.50"), "u1", None)
    model = "test-model"
    monkeypatch.setenv("LLM_MODEL", model)
    reset_settings_cache()
    settle(reserve(attempt_id, model, 300, 1000), 10_000, 5_000)
    assert Decimal(_status(client, site_id)["ai_spent_month_usd"]) == Decimal("0.02")


def test_an_old_watch_with_no_match_is_suggested_for_pausing(client: TestClient) -> None:
    site_id = _named_site("Alpha", "u1")
    assert _status(client, site_id)["watch"]["suggest_pause"] is False
    _execute("UPDATE watches SET created_at = now() - interval '61 days'")
    assert _status(client, site_id)["watch"]["suggest_pause"] is True


def test_the_list_holds_the_callers_sites_by_name(client: TestClient) -> None:
    bravo = _named_site("Bravo", "u1")
    alpha = _named_site("Alpha", "u1")
    _named_site("Charlie", "u2")
    _execute("UPDATE watches SET status = 'paused' WHERE site_id = %s", bravo)
    response = _get(client, "/v1/sites")
    assert response.status_code == 200, response.text
    assert [site["site_id"] for site in response.json()["sites"]] == [alpha, bravo]
    assert [site["site_id"] for site in owner_sites("u1")] == [alpha, bravo]


def test_an_owner_with_no_watch_gets_an_empty_list(client: TestClient) -> None:
    _named_site("Alpha", "u1")
    response = _get(client, "/v1/sites", "u2")
    assert (response.status_code, response.json()) == (200, {"sites": []})


def test_each_owner_sees_only_their_own_watch(client: TestClient) -> None:
    site_id = _named_site("Alpha", "u1")
    watch_id = create_watch(site_id, "u2", Criteria(role_keywords=["Designer"]))
    mine, theirs = _status(client, site_id, "u2"), _status(client, site_id, "u1")
    assert mine["watch"]["watch_id"] == watch_id
    assert mine["watch"]["criteria"]["role_keywords"] == ["Designer"]
    assert theirs["watch"]["watch_id"] != watch_id
    assert theirs["watch"]["criteria"]["role_keywords"] == []


def test_the_runs_route_is_newest_first_and_honours_limit(client: TestClient) -> None:
    site_id = _named_site("Alpha", "u1")
    runs = [start_run(site_id, None, RunKind.COLLECT) for _ in range(3)]
    path = f"/v1/sites/{site_id}/runs"
    assert [run["run_id"] for run in _get(client, path).json()["runs"]] == runs[::-1]
    assert [run["run_id"] for run in _get(client, path, limit=2).json()["runs"]] == runs[:0:-1]
    for limit in (0, 101):
        assert _get(client, path, limit=limit).status_code == 400


def test_another_owner_gets_404(client: TestClient) -> None:
    site_id = _named_site("Alpha", "u1")
    assert site_status(site_id, "u2") is None
    for path in (f"/v1/sites/{site_id}", f"/v1/sites/{site_id}/runs"):
        response = _get(client, path, "u2")
        assert (response.status_code, response.json()) == (404, NOT_FOUND)
