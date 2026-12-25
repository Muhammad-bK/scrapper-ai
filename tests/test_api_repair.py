"""Starting a repair through the API (ticket T-603, SDD 14 and 10.1).

Every AI answer comes from tests/fake_ai.py and every page from the hand-written `needs_ai` and
`changed_site` sites. An autouse fixture makes any real AI call or live fetch fail the test.
"""

from collections.abc import Iterator
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import src.repair
import src.setup_flow
from src.ai_policy import AiStep
from src.api import app
from src.collect import collect_site
from src.config import reset_settings_cache
from src.db import connection
from src.models import Criteria, RecipeOrigin, SiteState
from src.recipe_io import load_recipe_file
from src.recipes import decide_recipe, get_active_recipe, save_recipe
from src.repair import run_repair
from src.sites import create_site, create_watch, get_site, set_site_state
from src.tasks import get_task
from tests.fake_ai import FakeAi
from tests.fixture_sites import FIXTURES, fixture_fetcher, fixture_recipe

MODEL = "test-model"
OWNER = "alice-marker"
URL = "https://work.quillfeather.example.test/team"
TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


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
    monkeypatch.setattr(src.repair, "generate_structured", _no_real_ai)
    monkeypatch.setattr(src.setup_flow, "LiveFetcher", _NoLiveFetcher)
    reset_settings_cache()
    with TestClient(app) as test_client:
        yield test_client
    reset_settings_cache()


@pytest.fixture
def site_id(client: TestClient) -> int:
    """The `needs_ai` site with a live recipe and six collected jobs, now failing."""
    site_id = create_site(URL, "Example Quillfeather Studio", [])
    create_watch(site_id, OWNER, Criteria())
    save_recipe(site_id, fixture_recipe("needs_ai"), RecipeOrigin.HAND)
    decide_recipe(site_id, 1, True, OWNER)
    collect_site(site_id, fixture_fetcher("needs_ai"))
    set_site_state(site_id, SiteState.NEEDS_ATTENTION)
    return site_id


def _offer(client: TestClient, site_id: int, owner_id: str = OWNER):
    return client.get(f"/v1/sites/{site_id}/setup", params={"owner_id": owner_id}, headers=AUTH)


def _start(client: TestClient, site_id: int, max_cost_usd: str = "0.25", owner_id: str = OWNER):
    body = {"owner_id": owner_id, "max_cost_usd": max_cost_usd}
    return client.post(f"/v1/sites/{site_id}/repair", json=body, headers=AUTH)


def _attempt(client: TestClient, site_id: int, attempt_id: int):
    return client.get(f"/v1/sites/{site_id}/attempts/{attempt_id}", params={"owner_id": OWNER}, headers=AUTH)


def _attempts() -> int:
    with connection() as conn:
        return conn.execute("SELECT count(*) AS n FROM ai_attempts").fetchone()["n"]


def test_the_offer_for_a_live_site_is_a_repair(client: TestClient, site_id: int) -> None:
    body = _offer(client, site_id).json()

    assert (body["mode"], body["can_start"], body["reason"]) == ("repair", True, None)
    assert Decimal(body["cap_usd"]) == Decimal("0.50")


def test_starting_queues_a_repair_and_changes_nothing_else(client: TestClient, site_id: int) -> None:
    before = (get_site(site_id)["state"], get_active_recipe(site_id))

    response = _start(client, site_id)

    assert response.status_code == 202, response.text
    body = response.json()
    assert Decimal(body["max_cost_usd"]) == Decimal("0.25")
    assert Decimal(body["cap_usd"]) == Decimal("0.50")
    task = get_task(body["task_id"])
    assert (task["kind"], task["state"], task["payload"]) == (
        "repair", "queued", {"attempt_id": body["attempt_id"]}
    )
    attempt = _attempt(client, site_id, body["attempt_id"]).json()
    assert (attempt["kind"], attempt["state"]) == ("repair", "running")
    assert (get_site(site_id)["state"], get_active_recipe(site_id)) == before
    offer = _offer(client, site_id).json()
    assert offer["can_start"] is False and "already running" in offer["reason"]


def test_a_missing_or_too_high_maximum_cost_is_refused(client: TestClient, site_id: int) -> None:
    missing = client.post(f"/v1/sites/{site_id}/repair", json={"owner_id": OWNER}, headers=AUTH)
    too_high = _start(client, site_id, "5.00")

    assert (missing.status_code, too_high.status_code) == (400, 400)
    assert too_high.json()["message"] == "The maximum cost is above the limit per attempt."
    assert _attempts() == 0


def test_starting_twice_is_a_conflict(client: TestClient, site_id: int) -> None:
    assert _start(client, site_id).status_code == 202

    response = _start(client, site_id)

    assert response.status_code == 409
    assert response.json()["error"] == "conflict"


def test_a_site_with_no_live_recipe_is_offered_a_set_up(client: TestClient) -> None:
    new_site = create_site("https://careers.example.test/jobs", "Example", [])
    create_watch(new_site, OWNER, Criteria())

    response = _start(client, new_site)

    assert response.status_code == 409
    assert "live recipe" in response.json()["message"]
    assert _offer(client, new_site).json()["mode"] == "setup"
    assert _attempts() == 0


def test_the_offer_says_why_a_live_site_cannot_be_repaired_now(client: TestClient, site_id: int) -> None:
    set_site_state(site_id, SiteState.PAUSED)

    offer = _offer(client, site_id).json()

    assert offer["mode"] == "repair" and offer["can_start"] is False and "paused" in offer["reason"]
    assert _start(client, site_id).status_code == 409


def test_another_owner_gets_404(client: TestClient, site_id: int) -> None:
    assert _offer(client, site_id, "u2").status_code == 404
    assert _start(client, site_id, owner_id="u2").status_code == 404
    assert _attempts() == 0


def test_a_finished_repair_is_read_through_the_attempt_route(client: TestClient, site_id: int) -> None:
    attempt_id = _start(client, site_id).json()["attempt_id"]
    recipe = load_recipe_file(FIXTURES / "changed_site" / "recipe_new.yaml")
    fake = FakeAi([AiStep(action="submit_recipe", recipe=recipe)])
    run_repair(attempt_id, fixture_fetcher("changed_site"), generate=fake)

    body = _attempt(client, site_id, attempt_id).json()

    assert (body["state"], body["kind"], body["recipe_version"]) == ("succeeded", "repair", 2)
