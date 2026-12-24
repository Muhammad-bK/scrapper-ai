"""Loading, reading and deciding on a recipe through the API (tickets T-301, T-407; SDD 10.1, 10.3, 12.9)."""

from collections.abc import Iterator
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from src.api import app
from src.config import reset_settings_cache
from src.models import Criteria
from src.recipes import get_recipe, store_sample
from src.sample import sample_recipe
from src.sites import create_site, create_watch
from src.tasks import complete, get_task, open_task
from tests.fixture_sites import FIXTURES, fixture_fetcher

HOST = "careers.example.test"
TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NOT_FOUND = {"error": "not_found", "message": "Not found.", "details": []}


@pytest.fixture
def client(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", TOKEN)
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "false")
    reset_settings_cache()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def site_id(client: TestClient) -> int:
    site = create_site(f"https://{HOST}/jobs", "Example", [HOST])
    create_watch(site, "u1", Criteria())
    return site


def _recipe() -> dict[str, Any]:
    return yaml.safe_load((FIXTURES / "simple_html" / "recipe.yaml").read_text("utf-8"))


def _load(client: TestClient, site_id: int, owner_id: str = "u1", recipe: dict | None = None):
    body = {"owner_id": owner_id, "recipe": _recipe() if recipe is None else recipe}
    return client.post(f"/v1/sites/{site_id}/recipes", json=body, headers=AUTH)


def _decide(client: TestClient, site_id: int, version: int, approve: bool, owner_id: str = "u1"):
    return client.post(
        f"/v1/sites/{site_id}/recipes/{version}/decision",
        json={"owner_id": owner_id, "approve": approve},
        headers=AUTH,
    )


def _finish_sample(site_id: int, version: int) -> None:
    """Close the sample task and store a sample, as the worker would."""
    task = open_task(site_id, "sample")
    complete(task["id"], {"version": version})
    store_sample(get_recipe(site_id, version)["id"], {"jobs": [{"title": "Invented job"}]})


# --- Loading ---


def test_loading_a_valid_recipe_queues_a_sample(client: TestClient, site_id: int) -> None:
    response = _load(client, site_id)
    assert response.status_code == 201
    body = response.json()
    assert body["site_id"] == site_id
    assert body["version"] == 1
    assert body["state"] == "proposed"
    assert body["origin"] == "hand"
    assert body["proven"] is False
    assert body["sample"] is None
    assert body["recipe"]["start_urls"] == [f"https://{HOST}/jobs"]
    task = get_task(body["task_id"])
    assert task["kind"] == "sample"
    assert task["site_id"] == site_id
    assert task["payload"] == {"version": 1}
    assert open_task(site_id, "sample")["id"] == body["task_id"]


def test_not_yours_and_not_there_give_the_same_404(client: TestClient, site_id: int) -> None:
    not_yours = _load(client, site_id, owner_id="u2")
    not_there = _load(client, 9999)
    assert not_yours.status_code == not_there.status_code == 404
    assert not_yours.json() == not_there.json() == NOT_FOUND
    assert get_recipe(site_id, 1) is None


def test_an_unknown_recipe_key_is_named(client: TestClient, site_id: int) -> None:
    recipe = {**_recipe(), "surprise_key": 1}
    response = _load(client, site_id, recipe=recipe)
    assert response.status_code == 422
    body = response.json()
    assert body["error"] == "recipe_invalid"
    assert any("surprise_key" in line for line in body["details"])
    assert open_task(site_id, "sample") is None


def test_a_start_url_on_another_host_is_refused(client: TestClient, site_id: int) -> None:
    recipe = {**_recipe(), "start_urls": ["https://elsewhere.example.test/jobs"]}
    response = _load(client, site_id, recipe=recipe)
    assert response.status_code == 422
    assert response.json()["error"] == "recipe_invalid"
    assert get_recipe(site_id, 1) is None
    assert open_task(site_id, "sample") is None


def test_a_second_load_while_the_sample_is_open_is_a_conflict(client: TestClient, site_id: int) -> None:
    assert _load(client, site_id).status_code == 201
    response = _load(client, site_id)
    assert response.status_code == 409
    assert response.json() == {
        "error": "conflict",
        "message": "A sample is already running for this site.",
        "details": [],
    }
    assert get_recipe(site_id, 2) is None


def test_a_body_without_owner_id_is_400_without_the_sent_values(client: TestClient, site_id: int) -> None:
    recipe = {**_recipe(), "notes": "secret-value-123"}
    response = client.post(f"/v1/sites/{site_id}/recipes", json={"recipe": recipe}, headers=AUTH)
    assert response.status_code == 400
    body = response.json()
    assert body["error"] == "invalid_request"
    assert body["message"] == "The request is not valid."
    assert body["details"] == ["body.owner_id: Field required"]
    assert "secret-value-123" not in response.text
    assert HOST not in response.text


def test_a_bad_owner_id_is_400_without_the_value(client: TestClient, site_id: int) -> None:
    response = _load(client, site_id, owner_id="has spaces and secret-value-456")
    assert response.status_code == 400
    assert response.json()["details"][0].startswith("body.owner_id: ")
    assert "secret-value-456" not in response.text


def test_an_extra_body_key_is_400(client: TestClient, site_id: int) -> None:
    response = client.post(
        f"/v1/sites/{site_id}/recipes",
        json={"owner_id": "u1", "recipe": _recipe(), "extra": "secret-value-789"},
        headers=AUTH,
    )
    assert response.status_code == 400
    assert response.json()["details"] == ["body.extra: Extra inputs are not permitted"]
    assert "secret-value-789" not in response.text


def test_a_body_that_is_not_json_is_400(client: TestClient, site_id: int) -> None:
    response = client.post(
        f"/v1/sites/{site_id}/recipes",
        content=b"{not json",
        headers={**AUTH, "Content-Type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"


# --- Reading ---


def test_get_returns_the_recipe_with_no_sample_yet(client: TestClient, site_id: int) -> None:
    loaded = _load(client, site_id).json()
    response = client.get(f"/v1/sites/{site_id}/recipes/1", params={"owner_id": "u1"}, headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["version"] == 1
    assert body["state"] == "proposed"
    assert body["sample"] is None
    assert body["validation"] is None
    assert body["decided_at"] is None
    assert body["task_id"] is None
    assert body["recipe"] == loaded["recipe"]


def test_get_shows_the_sample_once_stored(client: TestClient, site_id: int) -> None:
    _load(client, site_id)
    _finish_sample(site_id, 1)
    body = client.get(f"/v1/sites/{site_id}/recipes/1", params={"owner_id": "u1"}, headers=AUTH).json()
    assert body["sample"] == {"jobs": [{"title": "Invented job"}]}


@pytest.mark.parametrize(
    ("path_site", "version", "owner_id"),
    [("mine", 2, "u1"), ("mine", 1, "u2"), (9999, 1, "u1")],
)
def test_get_of_a_missing_or_foreign_version_is_404(
    client: TestClient, site_id: int, path_site: object, version: int, owner_id: str
) -> None:
    _load(client, site_id)
    target = site_id if path_site == "mine" else path_site
    response = client.get(
        f"/v1/sites/{target}/recipes/{version}", params={"owner_id": owner_id}, headers=AUTH
    )
    assert response.status_code == 404
    assert response.json() == NOT_FOUND


def test_get_without_owner_id_is_400(client: TestClient, site_id: int) -> None:
    _load(client, site_id)
    response = client.get(f"/v1/sites/{site_id}/recipes/1", headers=AUTH)
    assert response.status_code == 400
    assert response.json()["details"] == ["query.owner_id: Field required"]


# --- Deciding ---


def test_approving_before_the_sample_is_a_conflict(client: TestClient, site_id: int) -> None:
    _load(client, site_id)
    response = _decide(client, site_id, 1, approve=True)
    assert response.status_code == 409
    assert response.json()["message"] == "The sample is not ready yet."
    assert get_recipe(site_id, 1)["state"] == "proposed"


def test_approving_after_the_sample_activates_and_queues_a_collection(
    client: TestClient, site_id: int
) -> None:
    _load(client, site_id)
    _finish_sample(site_id, 1)
    response = _decide(client, site_id, 1, approve=True)
    assert response.status_code == 200
    body = response.json()
    assert body["site_id"] == site_id
    assert body["version"] == 1
    assert body["state"] == "active"
    assert body["site_state"] == "active"
    task = get_task(body["task_id"])
    assert task["kind"] == "collect"
    assert task["site_id"] == site_id
    assert get_recipe(site_id, 1)["decided_by"] == "u1"

    again = _decide(client, site_id, 1, approve=True)
    assert again.status_code == 409
    assert again.json() == {
        "error": "conflict",
        "message": "This recipe is not waiting for a decision.",
        "details": [],
    }


def _sample_with_checks(site_id: int, version: int) -> None:
    """Close the sample task and run the real sample, with its checks, on the fixture pages."""
    task = open_task(site_id, "sample")
    complete(task["id"], {"version": version})
    sample_recipe(site_id, version, fixture_fetcher("simple_html"))


def _wrong_anchor_recipe() -> dict[str, Any]:
    recipe = _recipe()
    recipe["listing"]["anchors"] = [{"css": "table#nowhere"}]
    return recipe


def test_a_recipe_that_failed_its_checks_cannot_be_approved(client: TestClient, site_id: int) -> None:
    _load(client, site_id, recipe=_wrong_anchor_recipe())
    _sample_with_checks(site_id, 1)
    assert get_recipe(site_id, 1)["validation"]["passed"] is False

    response = _decide(client, site_id, 1, approve=True)

    assert response.status_code == 409
    assert response.json() == {
        "error": "conflict",
        "message": "This recipe failed its checks and cannot be approved.",
        "details": [],
    }
    assert get_recipe(site_id, 1)["state"] == "proposed"
    assert open_task(site_id, "collect") is None


def test_a_recipe_that_failed_its_checks_can_be_rejected(client: TestClient, site_id: int) -> None:
    _load(client, site_id, recipe=_wrong_anchor_recipe())
    _sample_with_checks(site_id, 1)

    response = _decide(client, site_id, 1, approve=False)

    assert response.status_code == 200
    assert response.json()["state"] == "rejected"


def test_a_recipe_that_passed_its_checks_is_approved_and_proven(client: TestClient, site_id: int) -> None:
    _load(client, site_id)
    _sample_with_checks(site_id, 1)

    response = _decide(client, site_id, 1, approve=True)

    assert response.status_code == 200
    assert response.json()["state"] == "active"
    assert get_recipe(site_id, 1)["proven"] is True


def test_rejecting_a_fresh_version(client: TestClient, site_id: int) -> None:
    _load(client, site_id)
    response = _decide(client, site_id, 1, approve=False)
    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "rejected"
    assert body["site_state"] == "registered"
    assert body["task_id"] is None
    assert open_task(site_id, "collect") is None


def test_deciding_for_someone_else_or_a_missing_version_is_404(client: TestClient, site_id: int) -> None:
    _load(client, site_id)
    _finish_sample(site_id, 1)
    for response in (
        _decide(client, site_id, 1, approve=True, owner_id="u2"),
        _decide(client, site_id, 2, approve=True),
        _decide(client, 9999, 1, approve=True),
    ):
        assert response.status_code == 404
        assert response.json() == NOT_FOUND
    assert get_recipe(site_id, 1)["state"] == "proposed"


# --- Token ---


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/v1/sites/{site}/recipes", {"owner_id": "u1", "recipe": {}}),
        ("GET", "/v1/sites/{site}/recipes/1?owner_id=u1", None),
        ("POST", "/v1/sites/{site}/recipes/1/decision", {"owner_id": "u1", "approve": True}),
        ("POST", "/v1/sites/{site}/recipes", {}),
        ("GET", "/v1/sites/{site}/recipes/1", None),
    ],
)
def test_every_route_needs_the_token(
    client: TestClient, site_id: int, method: str, path: str, body: dict | None
) -> None:
    response = client.request(method, path.format(site=site_id), json=body)
    assert response.status_code == 401
    assert response.json()["error"] == "unauthorized"
