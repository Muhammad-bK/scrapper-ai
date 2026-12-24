"""Starting a collection and reading tasks and runs through the API (ticket T-302, SDD 10.1, 10.3)."""

from collections.abc import Iterator

import pytest
import yaml
from fastapi.testclient import TestClient

from src.api import app
from src.config import reset_settings_cache
from src.models import Completeness, Criteria, Outcome, Reason, RecipeOrigin, RunKind, TaskKind
from src.recipe_io import parse_recipe
from src.recipes import decide_recipe, save_recipe
from src.runs import RunCounts, RunDecision, finish_run, start_run
from src.sites import create_site, create_watch
from src.tasks import complete, enqueue, fail, get_task
from tests.fixture_sites import FIXTURES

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


def _activate_recipe(site_id: int) -> None:
    body = yaml.safe_load((FIXTURES / "simple_html" / "recipe.yaml").read_text("utf-8"))
    row = save_recipe(site_id, parse_recipe(body), RecipeOrigin.HAND)
    decide_recipe(site_id, row["version"], True, "u1")


def _start(client: TestClient, site_id: int, owner_id: str = "u1"):
    return client.post(f"/v1/sites/{site_id}/collections", json={"owner_id": owner_id}, headers=AUTH)


def _get(client: TestClient, path: str, owner_id: str = "u1"):
    return client.get(path, params={"owner_id": owner_id}, headers=AUTH)


def _finished_run(site_id: int) -> int:
    run_id = start_run(site_id, None, RunKind.COLLECT)
    decision = RunDecision(
        outcome=Outcome.PARTIAL_COVERAGE,
        reason=Reason.VALIDATION_FAILED,
        complete=False,
        completeness=Completeness.UNVERIFIED,
    )
    counts = RunCounts(
        seen=7, site_count=9, incomplete=1, new=3, changed=2, closed=4, pages=5, requests=6, bytes=8000
    )
    finish_run(run_id, decision, counts, "two jobs missing")
    return run_id


# --- Starting a collection ---


def test_starting_a_collection_queues_a_task(client: TestClient, site_id: int) -> None:
    _activate_recipe(site_id)
    response = _start(client, site_id)
    assert response.status_code == 202
    assert list(response.json()) == ["task_id"]
    task = get_task(response.json()["task_id"])
    assert task["state"] == "queued"
    assert task["kind"] == "collect"
    assert task["site_id"] == site_id


def test_starting_it_again_is_a_conflict(client: TestClient, site_id: int) -> None:
    _activate_recipe(site_id)
    assert _start(client, site_id).status_code == 202
    response = _start(client, site_id)
    assert response.status_code == 409
    assert response.json() == {
        "error": "conflict",
        "message": "A collection is already queued for this site.",
        "details": [],
    }


def test_a_site_with_no_active_recipe_is_a_conflict(client: TestClient, site_id: int) -> None:
    response = _start(client, site_id)
    assert response.status_code == 409
    assert response.json() == {
        "error": "conflict",
        "message": "This site has no approved recipe.",
        "details": [],
    }


def test_a_bad_or_extra_body_is_400_without_the_value(client: TestClient, site_id: int) -> None:
    for body in ({"owner_id": "bad id!"}, {"owner_id": "u1", "extra": "secret-value-123"}, {}):
        response = client.post(f"/v1/sites/{site_id}/collections", json=body, headers=AUTH)
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_request"
        assert "secret-value-123" not in response.text
        assert "bad id!" not in response.text


# --- Owner isolation and missing things ---


def test_another_owner_gets_the_same_404_as_for_nothing(client: TestClient, site_id: int) -> None:
    _activate_recipe(site_id)
    task_id = _start(client, site_id).json()["task_id"]
    run_id = _finished_run(site_id)
    answers = (
        _start(client, site_id, owner_id="u2"),
        _start(client, 9999),
        _get(client, f"/v1/tasks/{task_id}", owner_id="u2"),
        _get(client, "/v1/tasks/9999"),
        _get(client, f"/v1/runs/{run_id}", owner_id="u2"),
        _get(client, "/v1/runs/9999"),
    )
    for response in answers:
        assert response.status_code == 404
        assert response.json() == NOT_FOUND


def test_a_task_without_a_site_is_404(client: TestClient, site_id: int) -> None:
    task_id = enqueue(TaskKind.RETENTION, None)
    response = _get(client, f"/v1/tasks/{task_id}")
    assert response.status_code == 404
    assert response.json() == NOT_FOUND


# --- Reading a task ---


def test_a_task_is_read_before_and_after_it_is_done(client: TestClient, site_id: int) -> None:
    _activate_recipe(site_id)
    task_id = _start(client, site_id).json()["task_id"]
    response = _get(client, f"/v1/tasks/{task_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["task_id"] == task_id
    assert body["kind"] == "collect"
    assert body["state"] == "queued"
    assert body["site_id"] == site_id
    assert body["result"] is None
    assert body["error"] is None
    assert body["created_at"]
    assert body["finished_at"] is None

    complete(task_id, {"run_id": 5})
    body = _get(client, f"/v1/tasks/{task_id}").json()
    assert body["state"] == "done"
    assert body["result"] == {"run_id": 5}
    assert body["finished_at"]


def test_a_failed_task_shows_its_scrubbed_error(client: TestClient, site_id: int) -> None:
    task_id = enqueue(TaskKind.COLLECT, site_id)
    fail(task_id, "request failed: Authorization: Bearer secret-value-456")
    response = _get(client, f"/v1/tasks/{task_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "failed"
    assert body["error"] == get_task(task_id)["error"]
    assert body["error"].startswith("request failed")
    assert "secret-value-456" not in response.text


# --- Reading a run ---


def test_a_finished_run_is_read_with_outcome_reason_and_counts(client: TestClient, site_id: int) -> None:
    run_id = _finished_run(site_id)
    response = _get(client, f"/v1/runs/{run_id}")
    assert response.status_code == 200
    body = response.json()
    assert body.pop("started_at")
    assert body.pop("finished_at")
    assert body == {
        "run_id": run_id,
        "site_id": site_id,
        "kind": "collect",
        "outcome": "partial_coverage",
        "reason": "validation_failed",
        "complete": False,
        "completeness": "unverified",
        "seen_count": 7,
        "site_count": 9,
        "incomplete_count": 1,
        "new_count": 3,
        "changed_count": 2,
        "closed_count": 4,
        "pages": 5,
        "requests": 6,
        "bytes": 8000,
        "detail": "two jobs missing",
    }


def test_a_run_that_has_not_finished_can_be_read(client: TestClient, site_id: int) -> None:
    run_id = start_run(site_id, None, RunKind.COLLECT)
    body = _get(client, f"/v1/runs/{run_id}").json()
    assert body["outcome"] is None
    assert body["reason"] == "none"
    assert body["finished_at"] is None


# --- Query and token ---


@pytest.mark.parametrize("path", ["/v1/tasks/1", "/v1/runs/1"])
def test_a_bad_or_missing_owner_id_in_the_query_is_400(client: TestClient, path: str) -> None:
    response = _get(client, path, owner_id="bad id!")
    assert response.status_code == 400
    assert response.json()["details"][0].startswith("query.owner_id: ")
    assert "bad id!" not in response.text
    assert client.get(path, headers=AUTH).status_code == 400


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/v1/sites/1/collections", {"owner_id": "u1"}),
        ("GET", "/v1/tasks/1?owner_id=u1", None),
        ("GET", "/v1/runs/1?owner_id=u1", None),
    ],
)
def test_every_route_needs_the_token(
    client: TestClient, method: str, path: str, body: dict | None
) -> None:
    response = client.request(method, path, json=body)
    assert response.status_code == 401
    assert response.json()["error"] == "unauthorized"
