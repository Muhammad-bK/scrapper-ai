"""Starting an AI set-up and reading an attempt through the API (ticket T-414, SDD 12.4 and 10.1).

Every AI answer comes from tests/fake_ai.py and every page from the hand-written `needs_ai` site. An
autouse fixture makes any real AI call or live fetch fail the test.
"""

from collections.abc import Iterator
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import src.setup_flow
from src.ai_policy import AiStep
from src.api import app
from src.budget import create_attempt, reserve
from src.config import reset_settings_cache
from src.db import connection
from src.models import AttemptKind, SiteState
from src.setup_flow import run_assessment, run_setup
from src.sites import create_site, get_site, set_site_state
from src.tasks import complete, get_task, open_task
from tests.fake_ai import FakeAi
from tests.fixture_sites import fixture_fetcher, fixture_recipe

MODEL = "test-model"
URL = "https://work.quillfeather.example.test/team"
HINT = "hint-marker: the jobs are under Team"
OWNER = "alice-marker"
TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
PRICE_SETTINGS = ("LLM_PRICE_INPUT_USD_PER_MTOK", "LLM_PRICE_OUTPUT_USD_PER_MTOK")


def _no_real_ai(*args: object, **kwargs: object) -> None:
    raise AssertionError("a test tried to make a real AI call")


class _NoLiveFetcher:
    def __init__(self, *args: object, **kwargs: object) -> None:
        raise AssertionError("a test tried to fetch a live page")


@pytest.fixture
def client(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", TOKEN)
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "false")
    monkeypatch.setenv("LLM_MODEL", MODEL)
    monkeypatch.setenv("LLM_PRICE_INPUT_USD_PER_MTOK", "1.00")
    monkeypatch.setenv("LLM_PRICE_OUTPUT_USD_PER_MTOK", "2.00")
    monkeypatch.setenv("SCRAPER_MIN_DESCRIPTION_CHARS", "200")
    for name in ("LLM_MODEL_STRONG", "AI_MAX_FETCHES", "AI_MAX_CALLS", "AI_MAX_SECONDS",
                 "AI_CAP_ATTEMPT_USD", "AI_CAP_SITE_MONTH_USD", "AI_CAP_TOTAL_MONTH_USD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(src.setup_flow, "generate_structured", _no_real_ai)
    monkeypatch.setattr(src.setup_flow, "LiveFetcher", _NoLiveFetcher)
    reset_settings_cache()
    with TestClient(app) as test_client:
        yield test_client
    reset_settings_cache()


@pytest.fixture
def site_id(client: TestClient) -> int:
    """A registered site, assessed as supported, for which plain analysis found no recipe."""
    response = client.post("/v1/sites", json={"owner_id": OWNER, "url": URL}, headers=AUTH)
    site_id = response.json()["site_id"]
    assert run_assessment(site_id, fixture_fetcher("needs_ai"))["recipe_version"] is None
    complete(open_task(site_id, "assess")["id"], {})
    return site_id


def _offer(client: TestClient, site_id: int, owner_id: str = OWNER):
    return client.get(f"/v1/sites/{site_id}/setup", params={"owner_id": owner_id}, headers=AUTH)


def _start(client: TestClient, site_id: int, max_cost_usd: str = "0.25", owner_id: str = OWNER,
           **fields: object):
    body = {"owner_id": owner_id, "max_cost_usd": max_cost_usd, **fields}
    return client.post(f"/v1/sites/{site_id}/setup", json=body, headers=AUTH)


def _attempt(client: TestClient, site_id: int, attempt_id: int, owner_id: str = OWNER):
    return client.get(
        f"/v1/sites/{site_id}/attempts/{attempt_id}", params={"owner_id": owner_id}, headers=AUTH
    )


def _count(table: str) -> int:
    with connection() as conn:
        return conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


def test_the_offer_shows_the_cap_and_what_is_left(client: TestClient, site_id: int) -> None:
    response = _offer(client, site_id)

    assert response.status_code == 200
    body = response.json()
    assert (body["site_id"], body["can_start"], body["reason"]) == (site_id, True, None)
    assert Decimal(body["cap_usd"]) == Decimal("0.50")
    assert Decimal(body["site_month_left_usd"]) == Decimal("2.00")
    assert Decimal(body["total_month_left_usd"]) == Decimal("10.00")
    assert _count("ai_attempts") == 0


def test_the_offer_without_a_price_says_why(
    client: TestClient, site_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in PRICE_SETTINGS:
        monkeypatch.delenv(name)
    reset_settings_cache()

    body = _offer(client, site_id).json()

    assert body["can_start"] is False and "price" in body["reason"]


@pytest.mark.parametrize(
    ("setting", "left", "words"),
    [
        ("AI_CAP_SITE_MONTH_USD", "site_month_left_usd", "site's AI budget"),
        ("AI_CAP_TOTAL_MONTH_USD", "total_month_left_usd", "AI budget for the month"),
    ],
)
def test_the_offer_with_no_money_left_never_goes_below_zero(
    client: TestClient, site_id: int, monkeypatch: pytest.MonkeyPatch, setting: str, left: str, words: str
) -> None:
    attempt_id = create_attempt(site_id, AttemptKind.SETUP, Decimal("0.50"), OWNER, None)
    reserve(attempt_id, MODEL, 3000, 4000)
    monkeypatch.setenv(setting, "0.001")  # less than what is already reserved
    reset_settings_cache()

    body = _offer(client, site_id).json()

    assert body["can_start"] is False and words in body["reason"]
    assert Decimal(body[left]) == 0


def test_the_offer_for_a_site_not_yet_assessed_says_why(client: TestClient) -> None:
    body = {"owner_id": OWNER, "url": URL}
    new_site = client.post("/v1/sites", json=body, headers=AUTH).json()["site_id"]

    offer = _offer(client, new_site).json()

    assert offer["can_start"] is False and "assessed" in offer["reason"]
    assert _start(client, new_site).status_code == 409


def test_starting_queues_a_set_up(client: TestClient, site_id: int) -> None:
    response = _start(client, site_id, hint=HINT)

    assert response.status_code == 202
    body = response.json()
    assert Decimal(body["max_cost_usd"]) == Decimal("0.25")
    assert Decimal(body["cap_usd"]) == Decimal("0.50")
    task = get_task(body["task_id"])
    assert (task["kind"], task["state"], task["site_id"]) == ("setup", "queued", site_id)
    assert task["payload"] == {"attempt_id": body["attempt_id"]}
    assert get_site(site_id)["state"] == SiteState.SETTING_UP
    attempt = _attempt(client, site_id, body["attempt_id"]).json()
    assert (attempt["kind"], attempt["state"], attempt["finished_at"]) == ("setup", "running", None)
    assert attempt["recipe_version"] is None and attempt["report"] is None
    assert Decimal(attempt["spent_usd"]) == 0
    offer = _offer(client, site_id).json()
    assert offer["can_start"] is False and "already running" in offer["reason"]


def test_there_is_no_start_without_a_maximum_cost(client: TestClient, site_id: int) -> None:
    response = client.post(f"/v1/sites/{site_id}/setup", json={"owner_id": OWNER}, headers=AUTH)

    assert response.status_code == 400
    assert any("max_cost_usd" in detail for detail in response.json()["details"])
    assert _count("ai_attempts") == 0


@pytest.mark.parametrize("cost", ["5.00", "0.5001", "0", "-1", "0.00001", "NaN", "Infinity"])
def test_a_bad_maximum_cost_is_refused(client: TestClient, site_id: int, cost: str) -> None:
    response = _start(client, site_id, cost)

    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"
    assert _count("ai_attempts") == 0
    assert get_site(site_id)["state"] == SiteState.REGISTERED


def test_a_cost_above_the_cap_has_a_plain_message(client: TestClient, site_id: int) -> None:
    message = _start(client, site_id, "5.00").json()["message"]
    assert message == "The maximum cost is above the limit per attempt."


@pytest.mark.parametrize("fields", [{"hint": "x" * 501}, {"unknown": 1}])
def test_a_long_hint_or_an_unknown_field_is_refused(
    client: TestClient, site_id: int, fields: dict
) -> None:
    assert _start(client, site_id, **fields).status_code == 400
    assert _count("ai_attempts") == 0


def test_starting_twice_is_a_conflict(client: TestClient, site_id: int) -> None:
    assert _start(client, site_id).status_code == 202

    response = _start(client, site_id)

    assert response.status_code == 409
    assert response.json()["error"] == "conflict"
    assert _count("ai_attempts") == 1


def test_starting_on_an_active_site_is_a_conflict(client: TestClient, site_id: int) -> None:
    set_site_state(site_id, SiteState.ACTIVE)

    assert _start(client, site_id).status_code == 409
    offer = _offer(client, site_id).json()
    assert offer["can_start"] is False and "active" in offer["reason"]
    assert _count("ai_attempts") == 0


def test_another_owner_gets_the_answer_of_a_missing_site(client: TestClient, site_id: int) -> None:
    attempt_id = _start(client, site_id).json()["attempt_id"]

    theirs = [
        _offer(client, site_id, "u2"),
        _start(client, site_id, owner_id="u2"),
        _start(client, site_id, "5.00", owner_id="u2"),
        _attempt(client, site_id, attempt_id, "u2"),
    ]
    missing = _offer(client, site_id + 1000)

    assert missing.status_code == 404
    assert [(r.status_code, r.json()) for r in theirs] == [(404, missing.json())] * 4
    assert _count("ai_attempts") == 1


def test_an_attempt_of_another_site_is_not_found(client: TestClient, site_id: int) -> None:
    other_site = create_site("https://careers.example.test/jobs", "Example", [])
    other_attempt = create_attempt(other_site, AttemptKind.SETUP, Decimal("0.25"), "u2", HINT)

    response = _attempt(client, site_id, other_attempt)

    assert response.status_code == 404
    assert response.json() == _attempt(client, site_id, other_attempt + 1000).json()
    # The other owner's own site path does not open it to this owner either.
    assert _attempt(client, other_site, other_attempt).status_code == 404


def test_a_finished_attempt_shows_what_it_tried_and_spent(client: TestClient, site_id: int) -> None:
    attempt_id = _start(client, site_id, hint=HINT).json()["attempt_id"]
    fake = FakeAi([AiStep(action="submit_recipe", recipe=fixture_recipe("needs_ai"))])
    run_setup(attempt_id, fixture_fetcher("needs_ai"), generate=fake)
    assert HINT in fake.prompts[0]

    response = _attempt(client, site_id, attempt_id)

    assert response.status_code == 200
    body = response.json()
    assert (body["attempt_id"], body["site_id"]) == (attempt_id, site_id)
    assert (body["state"], body["calls"], body["fetches"], body["recipe_version"]) == ("succeeded", 1, 0, 1)
    assert Decimal(body["spent_usd"]) == Decimal("0.0014")
    assert body["report"]["steps"]
    assert body["finished_at"] is not None
    assert "hint-marker" not in response.text and OWNER not in response.text
