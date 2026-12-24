"""Health, the service token and the error body (SEC-7, SDD 10)."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from src.api import app
from src.config import reset_settings_cache

UNAUTHORIZED = {"error": "unauthorized", "message": "The token is missing or wrong.", "details": []}


def _set_tokens(monkeypatch: pytest.MonkeyPatch, tokens: str) -> None:
    # An empty value counts as unset. Setting it, not deleting it, keeps a local .env from filling it in.
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", tokens)
    reset_settings_cache()


@pytest.fixture
def client(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    _set_tokens(monkeypatch, "old,new")
    with TestClient(app) as test_client:
        yield test_client


def test_health_needs_no_token(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.1.0"}


def test_ping_without_a_token_is_refused(client: TestClient) -> None:
    response = client.get("/v1/ping")
    assert response.status_code == 401
    assert response.json() == UNAUTHORIZED


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_documentation_pages_are_off(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 404
    assert response.json()["error"] == "not_found"


@pytest.mark.parametrize(
    "header",
    ["Bearer wrong", "wrong-shape", "old", "Basic old", "Bearer old new", "Bearer ", b"Bearer \xe9"],
)
def test_a_bad_header_is_refused(client: TestClient, header: str | bytes) -> None:
    response = client.get("/v1/ping", headers={"Authorization": header})
    assert response.status_code == 401
    assert response.json() == UNAUTHORIZED


@pytest.mark.parametrize("token", ["old", "new"])
def test_each_configured_token_works(client: TestClient, token: str) -> None:
    response = client.get("/v1/ping", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json() == {"pong": True}


@pytest.mark.parametrize("header", ["Bearer ", "Bearer old"])
def test_no_configured_token_refuses_everything(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, header: str
) -> None:
    _set_tokens(monkeypatch, "")
    response = client.get("/v1/ping", headers={"Authorization": header})
    assert response.status_code == 401


def test_another_error_status_has_the_same_body_shape(client: TestClient) -> None:
    response = client.post("/health")
    assert response.status_code == 405
    assert response.json() == {
        "error": "invalid_request",
        "message": "The request is not valid.",
        "details": [],
    }
