"""Registering a careers URL through the API (ticket T-413, SDD 12.1 and 10.1)."""

from collections.abc import Iterator

import pytest
import yaml
from fastapi.testclient import TestClient

from src.api import app
from src.collect import collect_site
from src.config import reset_settings_cache
from src.db import connection
from src.models import RecipeOrigin, SiteState
from src.recipe_io import parse_recipe
from src.recipes import decide_recipe, save_recipe
from src.sites import get_site, get_watch, set_site_state
from src.tasks import complete, get_task, open_task
from tests.fixture_sites import FIXTURES, fixture_fetcher

HOST = "careers.example.test"
URL = f"https://{HOST}/jobs"
OTHER_SPELLING = "HTTPS://Careers.Example.test:443/jobs/?utm_source=x#top"
TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", TOKEN)
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "false")
    reset_settings_cache()
    with TestClient(app) as test_client:
        yield test_client


def _register(client: TestClient, owner_id: str = "u1", url: str = URL, **fields: object):
    body = {"owner_id": owner_id, "url": url, **fields}
    return client.post("/v1/sites", json=body, headers=AUTH)


def _count(table: str) -> int:
    with connection() as conn:
        return conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


def _finish_assessment(site_id: int) -> None:
    complete(open_task(site_id, "assess")["id"], {})


def _activate(site_id: int) -> None:
    """Approve the `simple_html` recipe and collect once, as an earlier set-up would have."""
    _finish_assessment(site_id)
    body = yaml.safe_load((FIXTURES / "simple_html" / "recipe.yaml").read_text("utf-8"))
    row = save_recipe(site_id, parse_recipe(body), RecipeOrigin.HAND)
    decide_recipe(site_id, row["version"], True, "u1")
    collect_site(site_id, fixture_fetcher("simple_html"))


def test_a_new_url_is_registered_and_assessed(client: TestClient) -> None:
    response = _register(client)
    assert response.status_code == 201
    body = response.json()
    assert body["already_known"] is False
    assert body["site_state"] == "registered"
    assert body["state_reason"] is None
    task = get_task(body["task_id"])
    assert (task["kind"], task["state"], task["site_id"]) == ("assess", "queued", body["site_id"])
    site = get_site(body["site_id"])
    assert site["name"] == HOST
    assert site["allowed_hosts"] == [HOST]
    assert get_watch(body["watch_id"])["owner_id"] == "u1"


def test_the_stored_url_is_the_normalised_one(client: TestClient) -> None:
    body = _register(client, url="HTTPS://Careers.Example.test/jobs/?utm_source=x#top", name="Acme").json()
    site = get_site(body["site_id"])
    assert (site["url"], site["name"]) == (URL, "Acme")


def test_a_second_owner_reuses_the_site(client: TestClient) -> None:
    first = _register(client, owner_id="alice-marker").json()
    response = _register(client, owner_id="u2", url=OTHER_SPELLING)
    assert response.status_code == 200
    body = response.json()
    assert body["already_known"] is True
    assert body["site_id"] == first["site_id"]
    assert body["watch_id"] != first["watch_id"]
    assert body["task_id"] is None
    assert _count("sites") == 1
    assert _count("tasks") == 1
    assert "alice-marker" not in response.text


def test_an_active_site_serves_a_second_owner_at_once(client: TestClient) -> None:
    site_id = _register(client, owner_id="alice-marker").json()["site_id"]
    _activate(site_id)
    tasks = _count("tasks")
    response = _register(client, owner_id="u2")
    body = response.json()
    assert (response.status_code, body["site_state"], body["task_id"]) == (200, "active", None)
    assert _count("tasks") == tasks
    assert "alice-marker" not in response.text
    pulled = client.get(
        f"/v1/watches/{body['watch_id']}/vacancies",
        params={"owner_id": "u2", "cursor": 0},
        headers=AUTH,
    ).json()
    assert len(pulled["vacancies"]) == 4


def test_the_same_owner_again_updates_the_watch(client: TestClient) -> None:
    first = _register(client).json()
    again = _register(client, criteria={"role_keywords": ["engineer"]}, interval_seconds=7200).json()
    assert again["watch_id"] == first["watch_id"]
    watch = get_watch(first["watch_id"])
    assert watch["criteria"]["role_keywords"] == ["engineer"]
    assert watch["interval_seconds"] == 7200
    assert _count("watches") == 1


def test_extra_hosts_are_stored_lower_case_without_repeats(client: TestClient) -> None:
    body = _register(client, extra_hosts=["API.example.test", "api.example.test", HOST]).json()
    assert get_site(body["site_id"])["allowed_hosts"] == [HOST, "api.example.test"]


@pytest.mark.parametrize("state", [SiteState.UNSUPPORTED, SiteState.REGISTERED])
def test_a_site_without_a_recipe_is_tried_again(client: TestClient, state: SiteState) -> None:
    site_id = _register(client).json()["site_id"]
    _finish_assessment(site_id)
    set_site_state(site_id, state, "Needs a login.")
    response = _register(client, extra_hosts=["jobs.example.test"])
    body = response.json()
    assert (response.status_code, body["site_state"], body["state_reason"]) == (200, "registered", None)
    assert open_task(site_id, "assess")["id"] == body["task_id"]
    site = get_site(site_id)
    assert (site["state"], site["state_reason"]) == ("registered", None)
    assert site["allowed_hosts"] == [HOST, "jobs.example.test"]


def test_an_active_site_ignores_extra_hosts(client: TestClient) -> None:
    site_id = _register(client).json()["site_id"]
    _activate(site_id)
    tasks = _count("tasks")
    body = _register(client, extra_hosts=["api.example.test"]).json()
    assert body["task_id"] is None
    assert get_site(site_id)["allowed_hosts"] == [HOST]
    assert _count("tasks") == tasks


def test_more_than_ten_hosts_is_400_and_changes_nothing(client: TestClient) -> None:
    site_id = _register(client, extra_hosts=[f"a{n}.example.test" for n in range(5)]).json()["site_id"]
    _register(client, extra_hosts=[f"b{n}.example.test" for n in range(4)])
    assert len(get_site(site_id)["allowed_hosts"]) == 10
    response = _register(client, owner_id="u2", extra_hosts=["c.example.test"])
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"
    assert len(get_site(site_id)["allowed_hosts"]) == 10
    assert _count("watches") == 1


@pytest.mark.parametrize("state", [SiteState.RETIRED, SiteState.PAUSED])
@pytest.mark.parametrize("has_recipe", [True, False])
def test_a_retired_or_paused_site_comes_back(client: TestClient, state: SiteState, has_recipe: bool) -> None:
    site_id = _register(client).json()["site_id"]
    if has_recipe:
        _activate(site_id)
    set_site_state(site_id, state, "No watch is left.")
    body = _register(client, owner_id="u2").json()
    expected = "active" if has_recipe else "registered"
    assert (body["site_state"], body["state_reason"], body["task_id"]) == (expected, None, None)
    assert get_site(site_id)["state"] == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/jobs",
        "http://[::1]/jobs",
        "http://2130706433/jobs",
        "ftp://example.test/",
        "https://user:pw@example.test/",
        "https://example.test:8443/",
        "http://[",
        "not a url",
    ],
)
def test_a_bad_url_is_400(client: TestClient, url: str) -> None:
    response = _register(client, url=url)
    assert response.status_code == 400
    assert response.json() == {
        "error": "invalid_request",
        "message": "that URL cannot be used",
        "details": [],
    }
    assert _count("sites") == _count("watches") == _count("tasks") == 0


@pytest.mark.parametrize(
    "host", ["127.0.0.1", "api.example.test/path", "api.example.test:443", "u@x.test", ""]
)
def test_a_bad_extra_host_is_400(client: TestClient, host: str) -> None:
    response = _register(client, extra_hosts=[host])
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"
    assert _count("sites") == 0


@pytest.mark.parametrize(
    "fields",
    [
        {"criteria": {"salary": 1}},
        {"criteria": {"role_keywords": [f"k{n}" for n in range(51)]}},
        {"interval_seconds": 60},
        {"extra_hosts": [f"a{n}.example.test" for n in range(6)]},
        {"surprise": 1},
    ],
)
def test_a_body_outside_the_rules_is_400(client: TestClient, fields: dict) -> None:
    response = _register(client, **fields)
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"
    assert _count("sites") == 0
