"""One owner never sees or changes another owner's watch, criteria or site (ticket T-511, SEC-13, PRV-1).

Set-up: owner `alice-marker` watches site A (the `simple_html` fixture) with criteria that hold the word
`secretcriterion`. Owner `bob-marker` watches site B (the `simple_json` fixture). Each site has an active
recipe, a proposed one, vacancies, a run, a task and an AI attempt.

Every route that names an owner or acts on an owner's data has an entry in CASES. A route that takes no
site, watch, run, task, recipe or attempt id is listed in NOT_OWNER_SCOPED with its reason, and has its own
"nothing leaks" test below. A new route in neither list fails `test_every_route_is_covered` (AGENTS.md 26).
"""

import json
import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal

import pytest
import yaml
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from httpx import Response

import src.setup_flow
from src.api import app
from src.budget import create_attempt
from src.collect import collect_site
from src.config import PROJECT_ROOT, reset_settings_cache
from src.db import connection
from src.models import AttemptKind, Criteria, RecipeOrigin, TaskKind
from src.recipes import decide_recipe, save_recipe
from src.sites import create_site, create_watch
from src.tasks import complete, enqueue
from tests.fixture_sites import FIXTURES, fixture_fetcher, fixture_recipe

ALICE = "alice-marker"
BOB = "bob-marker"
SECRET = "secretcriterion"
MARKERS = (ALICE, SECRET)
TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NOT_FOUND = {"error": "not_found", "message": "Not found.", "details": []}
MISSING_ID = 987654
# Alice's criteria: they match the "Working Student" jobs of site A, and they carry the secret word.
ALICE_CRITERIA = Criteria(role_keywords=["Working Student"], excluded_title_keywords=[SECRET])
BOB_CRITERIA = Criteria(role_keywords=["Research Assistant"])
# The tables an isolation case must leave exactly as they were.
SNAPSHOT_TABLES = (
    "sites", "watches", "recipes", "tasks", "vacancies", "runs", "ai_attempts", "ai_calls", "service_state",
)  # fmt: skip


@dataclass(frozen=True)
class Case:
    """How to call one route. `{name}` in the path, or a body value "{name}", is taken from a context."""

    path: str
    owner_in: str  # "query" or "body"
    body: dict | None = None
    own_status: int = 200  # the status of Bob's call on his own site B
    shared_status: int = 200  # the status of Bob's call on site A, once he watches it too

    def request(self, client: TestClient, method: str, ctx: dict, owner_id: str) -> Response:
        path = re.sub(r"\{(\w+)\}", lambda match: str(ctx[match[1]]), self.path)
        body = {key: _fill(value, ctx) for key, value in (self.body or {}).items()}
        params = None
        if self.owner_in == "query":
            params = {"owner_id": owner_id}
        else:
            body["owner_id"] = owner_id
        return client.request(
            method, path, params=params, json=body if self.owner_in == "body" else None, headers=AUTH
        )


def _fill(value: object, ctx: dict) -> object:
    if isinstance(value, str) and re.fullmatch(r"\{\w+\}", value):
        return ctx[value[1:-1]]
    return value


# Every route that takes an owner id and a site, watch, run, task, recipe or attempt id.
CASES: dict[tuple[str, str], Case] = {
    ("GET", "/v1/sites/{site_id}"): Case("/v1/sites/{site}", "query"),
    ("GET", "/v1/sites/{site_id}/runs"): Case("/v1/sites/{site}/runs", "query"),
    ("POST", "/v1/sites/{site_id}/recipes"): Case(
        "/v1/sites/{site}/recipes", "body", {"recipe": "{recipe}"}, own_status=201, shared_status=201
    ),
    ("GET", "/v1/sites/{site_id}/recipes/{version}"): Case("/v1/sites/{site}/recipes/{version}", "query"),
    ("POST", "/v1/sites/{site_id}/recipes/{version}/decision"): Case(
        "/v1/sites/{site}/recipes/{proposed}/decision", "body", {"approve": False}
    ),
    ("GET", "/v1/sites/{site_id}/recipes"): Case("/v1/sites/{site}/recipes", "query"),
    # `version` is the live one, which cannot be restored: 409 for its owner. tests/test_rollback.py
    # covers the successful answer.
    ("POST", "/v1/sites/{site_id}/recipes/{version}/rollback"): Case(
        "/v1/sites/{site}/recipes/{version}/rollback", "body", own_status=409, shared_status=409
    ),
    ("POST", "/v1/sites/{site_id}/collections"): Case(
        "/v1/sites/{site}/collections", "body", own_status=202, shared_status=202
    ),
    ("POST", "/v1/sites/{site_id}/stop"): Case("/v1/sites/{site}/stop", "body"),
    ("POST", "/v1/sites/{site_id}/resume"): Case("/v1/sites/{site}/resume", "body"),
    ("GET", "/v1/sites/{site_id}/setup"): Case("/v1/sites/{site}/setup", "query"),
    # Both sites have a live recipe, so set-up is refused with 409. The refusal must not leak either.
    ("POST", "/v1/sites/{site_id}/setup"): Case(
        "/v1/sites/{site}/setup", "body", {"max_cost_usd": "0.10"}, own_status=409, shared_status=409
    ),
    ("POST", "/v1/sites/{site_id}/repair"): Case(
        "/v1/sites/{site}/repair", "body", {"max_cost_usd": "0.10"}, own_status=202, shared_status=202
    ),
    ("GET", "/v1/sites/{site_id}/attempts/{attempt_id}"): Case(
        "/v1/sites/{site}/attempts/{attempt}", "query"
    ),
    ("GET", "/v1/tasks/{task_id}"): Case("/v1/tasks/{task}", "query"),
    ("GET", "/v1/runs/{run_id}"): Case("/v1/runs/{run}", "query"),
    # The pull carries the coverage counts and records a match for the pause suggestion (COL-10).
    ("GET", "/v1/watches/{watch_id}/vacancies"): Case("/v1/watches/{watch}/vacancies", "query"),
    ("GET", "/v1/watches/{watch_id}/held-back"): Case("/v1/watches/{watch}/held-back", "query"),
    ("PATCH", "/v1/watches/{watch_id}"): Case(
        "/v1/watches/{watch}", "body", {"criteria": {"role_keywords": ["Designer"]}}
    ),
    ("DELETE", "/v1/watches/{watch_id}"): Case(
        "/v1/watches/{watch}", "query", own_status=204, shared_status=204
    ),
}

# Routes with no site, watch, run, task, recipe or attempt id. Each has a "nothing leaks" test below.
NOT_OWNER_SCOPED: dict[tuple[str, str], str] = {
    ("GET", "/health"): "no token and no id: only the service status (test_routes_without_owner_data)",
    ("GET", "/v1/ping"): "no id: only checks the token (test_routes_without_owner_data)",
    ("POST", "/v1/stop-all"): "no id: the service-wide switch (test_routes_without_owner_data)",
    ("POST", "/v1/resume-all"): "no id: the service-wide switch (test_routes_without_owner_data)",
    ("GET", "/v1/sites"): "takes no resource id; lists only the caller's sites (test_site_list)",
    ("POST", "/v1/sites"): "creates a watch and takes no existing id (test_register_shared_site)",
    ("DELETE", "/v1/owners/{owner_id}"): "takes the owner id itself, no other id (test_owner_removal)",
    ("GET", "/v1/costs"): "takes no resource id; lists only the caller's sites",
    ("GET", "/v1/health/full"): "totals only (test_full_health_holds_totals_only)",
}


def _no_real_ai(*args: object, **kwargs: object) -> None:
    raise AssertionError("a test tried to make a real AI call")


class _NoLiveFetcher:
    def __init__(self, *args: object, **kwargs: object) -> None:
        raise AssertionError("a test tried to fetch a live page")


@pytest.fixture
def client(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", TOKEN)
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "false")
    for name in ("AI_CAP_ATTEMPT_USD", "AI_CAP_SITE_MONTH_USD", "AI_CAP_TOTAL_MONTH_USD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(src.setup_flow, "generate_structured", _no_real_ai)
    monkeypatch.setattr(src.setup_flow, "LiveFetcher", _NoLiveFetcher)
    reset_settings_cache()
    with TestClient(app) as test_client:
        yield test_client
    reset_settings_cache()


def _recipe_body(fixture: str) -> dict:
    return yaml.safe_load((FIXTURES / fixture / "recipe.yaml").read_text("utf-8"))


def _site(fixture: str, owner_id: str, criteria: Criteria) -> dict:
    """An active, collected site watched by one owner, with a proposed version, a task and an attempt."""
    recipe = fixture_recipe(fixture)
    site_id = create_site(recipe.start_urls[0], "Example", [])
    watch_id = create_watch(site_id, owner_id, criteria)
    active = save_recipe(site_id, recipe, RecipeOrigin.HAND)
    decide_recipe(site_id, active["version"], True, owner_id)
    run_id = collect_site(site_id, fixture_fetcher(fixture))
    proposed = save_recipe(site_id, recipe, RecipeOrigin.HAND)
    task_id = enqueue(TaskKind.ASSESS, site_id)
    complete(task_id, {"done": True})
    attempt_id = create_attempt(
        site_id, AttemptKind.SETUP, Decimal("0.10"), owner_id, f"{owner_id} says {SECRET}"
    )
    return {
        "site": site_id,
        "watch": watch_id,
        "version": active["version"],
        "proposed": proposed["version"],
        "run": run_id,
        "task": task_id,
        "attempt": attempt_id,
        "recipe": _recipe_body(fixture),
        "url": recipe.start_urls[0],
    }


@pytest.fixture
def world(client: TestClient) -> dict[str, dict]:
    """Alice's site A and Bob's site B, plus a context in which every id is missing."""
    alice = _site("simple_html", ALICE, ALICE_CRITERIA)
    bob = _site("simple_json", BOB, BOB_CRITERIA)
    missing = {**alice, **{key: MISSING_ID for key in ("site", "watch", "version", "proposed", "run",
                                                       "task", "attempt")}}  # fmt: skip
    return {"alice": alice, "bob": bob, "missing": missing}


def _snapshot() -> dict[str, list]:
    with connection() as conn:
        return {
            table: [json.dumps(row, default=str, sort_keys=True)
                    for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()]  # noqa: S608
            for table in SNAPSHOT_TABLES
        }  # fmt: skip


def _leaks(text: str) -> list[str]:
    return [marker for marker in MARKERS if marker in text]


def _log_leaks(caplog: pytest.LogCaptureFixture) -> list[str]:
    lines = [record.getMessage() for record in caplog.records] + [caplog.text]
    return sorted({marker for line in lines for marker in _leaks(line)})


def _pause_alice(client: TestClient, alice: dict) -> None:
    response = client.patch(
        f"/v1/watches/{alice['watch']}", json={"owner_id": ALICE, "status": "paused"}, headers=AUTH
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "paused"


def _register_bob_on_a(client: TestClient, alice: dict) -> dict:
    """Bob registers site A's URL and becomes its second watcher. Returns his context on site A."""
    response = client.post(
        "/v1/sites",
        json={"owner_id": BOB, "url": alice["url"], "criteria": BOB_CRITERIA.model_dump()},
        headers=AUTH,
    )
    assert response.status_code == 200, response.text
    assert response.json()["already_known"] is True
    assert _leaks(response.text) == []
    return {**alice, "watch": response.json()["watch_id"]}


def _case_params() -> list:
    return [pytest.param(route, id=f"{route[0]} {route[1]}") for route in CASES]


# --- 1, 3 and 6: Bob against Alice's things gets "not found", like a missing thing, and nothing changes ---


@pytest.mark.parametrize("route", _case_params())
def test_not_yours_is_not_there(
    route: tuple[str, str], client: TestClient, world: dict, caplog: pytest.LogCaptureFixture
) -> None:
    method, case = route[0], CASES[route]
    alice, bob, missing = world["alice"], world["bob"], world["missing"]
    # A missing child on Bob's own site answers the same as well.
    missing_child = {**bob, "version": MISSING_ID, "proposed": MISSING_ID, "attempt": MISSING_ID}
    has_child = any(name in case.path for name in ("{version}", "{proposed}", "{attempt}"))

    for status in ("active", "paused"):  # a paused watch is still Alice's (SDD 10)
        if status == "paused":
            _pause_alice(client, alice)
        caplog.clear()
        caplog.set_level(logging.DEBUG)
        before = _snapshot()

        theirs = case.request(client, method, alice, BOB)
        assert (theirs.status_code, theirs.json()) == (404, NOT_FOUND), f"{status}: {theirs.text}"
        assert _snapshot() == before, f"Bob's call changed Alice's data ({status} watch)"

        gone = case.request(client, method, missing, BOB)
        assert (gone.status_code, gone.json()) == (theirs.status_code, theirs.json())
        if has_child:
            child = case.request(client, method, missing_child, BOB)
            assert (child.status_code, child.json()) == (theirs.status_code, theirs.json())
        assert _snapshot() == before
        assert _log_leaks(caplog) == []


def test_a_paused_watch_still_lets_its_owner_read(client: TestClient, world: dict) -> None:
    """The 404 above comes from ownership, not from the pause: Alice still reads her site while paused."""
    alice = world["alice"]
    _pause_alice(client, alice)
    for path in (
        f"/v1/sites/{alice['site']}",
        f"/v1/sites/{alice['site']}/runs",
        "/v1/sites",
        f"/v1/sites/{alice['site']}/recipes/{alice['version']}",
        f"/v1/sites/{alice['site']}/setup",
        f"/v1/sites/{alice['site']}/attempts/{alice['attempt']}",
        f"/v1/tasks/{alice['task']}",
        f"/v1/runs/{alice['run']}",
        f"/v1/watches/{alice['watch']}/vacancies",
    ):
        response = client.get(path, params={"owner_id": ALICE}, headers=AUTH)
        assert response.status_code == 200, f"{path}: {response.text}"


# --- 2: the table is complete ---


def _all_routes() -> set[tuple[str, str]]:
    """Every method and path: from the routes themselves, the generated schema and the contract file."""
    routes = {
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods - {"HEAD", "OPTIONS"}
    }
    for paths in (app.openapi()["paths"],
                  json.loads((PROJECT_ROOT / "docs" / "openapi.json").read_text("utf-8"))["paths"]):
        routes |= {(method.upper(), path) for path, operations in paths.items() for method in operations}
    return routes


def test_every_route_is_covered() -> None:
    routes = _all_routes()
    assert routes
    missing = [
        f"Add an isolation case for {method} {path} to tests/test_isolation.py."
        for method, path in sorted(routes)
        if (method, path) not in CASES and (method, path) not in NOT_OWNER_SCOPED
    ]
    assert missing == []
    assert set(CASES) & set(NOT_OWNER_SCOPED) == set()
    assert sorted((set(CASES) | set(NOT_OWNER_SCOPED)) - routes) == [], "a listed route no longer exists"
    for (method, path), reason in NOT_OWNER_SCOPED.items():
        assert reason.strip(), f"{method} {path} needs a reason"
        ids = {"{site_id}", "{watch_id}", "{run_id}", "{task_id}", "{version}", "{attempt_id}"}
        assert not any(name in path for name in ids), f"{method} {path} takes an id: give it a CASE"


# --- 4 and 6: nothing leaks in good answers ---


@pytest.mark.parametrize("route", _case_params())
def test_good_answers_hold_nothing_of_alice(
    route: tuple[str, str], client: TestClient, world: dict, caplog: pytest.LogCaptureFixture
) -> None:
    method, case = route[0], CASES[route]
    caplog.set_level(logging.DEBUG)
    caplog.clear()

    own = case.request(client, method, world["bob"], BOB)
    assert own.status_code == case.own_status, own.text
    assert _leaks(own.text) == []

    # Bob watches site A too: the site's recipe, run, task and attempt are shared, Alice's part is not.
    shared = case.request(client, method, _register_bob_on_a(client, world["alice"]), BOB)
    assert shared.status_code == case.shared_status, shared.text
    assert _leaks(shared.text) == []
    assert _log_leaks(caplog) == []


def test_register_shared_site(client: TestClient, world: dict, caplog: pytest.LogCaptureFixture) -> None:
    """Registering site A again makes Bob a second watcher. Alice's watch and criteria stay as they were."""
    alice = world["alice"]
    with connection() as conn:
        before = conn.execute("SELECT * FROM watches WHERE id = %s", (alice["watch"],)).fetchone()
    caplog.set_level(logging.DEBUG)
    caplog.clear()
    bob_on_a = _register_bob_on_a(client, alice)
    assert bob_on_a["watch"] != alice["watch"]
    # A new URL answers without Alice's data too.
    fresh = client.post(
        "/v1/sites", json={"owner_id": BOB, "url": "https://new.example.test/jobs"}, headers=AUTH
    )
    assert fresh.status_code == 201, fresh.text
    assert _leaks(fresh.text) == []
    assert _log_leaks(caplog) == []
    with connection() as conn:
        after = conn.execute("SELECT * FROM watches WHERE id = %s", (alice["watch"],)).fetchone()
    assert after == before


def test_owner_removal(client: TestClient, world: dict, caplog: pytest.LogCaptureFixture) -> None:
    """Bob removing himself touches nothing of Alice's, even on the site they share."""
    _register_bob_on_a(client, world["alice"])
    query = (
        "SELECT (SELECT json_agg(w ORDER BY id) FROM watches w WHERE owner_id = %(o)s) AS watches,"
        " (SELECT json_agg(a ORDER BY id) FROM ai_attempts a WHERE requested_by = %(o)s) AS attempts,"
        " (SELECT json_agg(r ORDER BY id) FROM recipes r WHERE decided_by = %(o)s) AS recipes"
    )
    with connection() as conn:
        before = conn.execute(query, {"o": ALICE}).fetchone()
    caplog.set_level(logging.DEBUG)
    caplog.clear()

    response = client.delete(f"/v1/owners/{BOB}", headers=AUTH)
    assert response.status_code == 200, response.text
    assert response.json()["watches_deleted"] == 2  # his watch on site B and on site A
    assert _leaks(response.text) == []
    unknown = client.delete("/v1/owners/nobody-here", headers=AUTH)
    assert unknown.json() == {
        "watches_deleted": 0, "attempts_cleared": 0, "recipes_cleared": 0, "sites_retired": 0,
    }  # fmt: skip
    assert _log_leaks(caplog) == []
    with connection() as conn:
        after = conn.execute(query, {"o": ALICE}).fetchone()
    assert after == before
    assert all(after[key] for key in ("watches", "attempts", "recipes"))


def test_routes_without_owner_data(
    client: TestClient, world: dict, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    caplog.clear()
    for method, path in (("GET", "/health"), ("GET", "/v1/ping"), ("POST", "/v1/stop-all"),
                         ("POST", "/v1/resume-all")):  # fmt: skip
        response = client.request(method, path, headers=AUTH)
        assert response.status_code == 200, f"{method} {path}: {response.text}"
        assert _leaks(response.text) == []
    assert _log_leaks(caplog) == []


def test_full_health_holds_totals_only(
    client: TestClient, world: dict, caplog: pytest.LogCaptureFixture
) -> None:
    """No owner id, no criteria, no site name and no address, also none with a query string."""
    query_url = f"https://query.example.test/jobs?team={SECRET}"
    site_id = create_site(query_url, "Nameful Employer", [])
    create_watch(site_id, ALICE, ALICE_CRITERIA)
    enqueue(TaskKind.ASSESS, site_id)
    caplog.set_level(logging.DEBUG)
    caplog.clear()

    response = client.get("/v1/health/full", headers=AUTH)

    assert response.status_code == 200, response.text
    assert response.json()["queued_tasks"] >= 1
    forbidden = (
        ALICE, BOB, SECRET, "Working Student", "Research Assistant", "Nameful", "Example",
        "example.test", "?team=", world["alice"]["url"], world["bob"]["url"],
    )  # fmt: skip
    assert [word for word in forbidden if word in response.text] == []
    assert _log_leaks(caplog) == []


def _sites(client: TestClient, owner_id: str) -> Response:
    response = client.get("/v1/sites", params={"owner_id": owner_id}, headers=AUTH)
    assert response.status_code == 200, response.text
    return response


def test_site_list(client: TestClient, world: dict, caplog: pytest.LogCaptureFixture) -> None:
    """Bob's list holds the sites he watches and nothing of Alice's, even on a site they share."""
    alice, bob = world["alice"], world["bob"]
    caplog.set_level(logging.DEBUG)
    caplog.clear()
    own = _sites(client, BOB)
    assert [site["site_id"] for site in own.json()["sites"]] == [bob["site"]]
    assert _leaks(own.text) == []
    assert _sites(client, "nobody-here").json() == {"sites": []}

    bob_on_a = _register_bob_on_a(client, alice)
    shared = _sites(client, BOB)
    watches = {site["site_id"]: site["watch"]["watch_id"] for site in shared.json()["sites"]}
    assert watches == {bob["site"]: bob["watch"], alice["site"]: bob_on_a["watch"]}
    assert _leaks(shared.text) == []
    assert _log_leaks(caplog) == []


def test_costs_list_only_the_callers_sites(
    client: TestClient, world: dict, caplog: pytest.LogCaptureFixture
) -> None:
    alice, bob = world["alice"], world["bob"]
    with connection() as conn:
        conn.execute("UPDATE sites SET name = 'alice-only-site' WHERE id = %s", (alice["site"],))
    caplog.set_level(logging.DEBUG)
    caplog.clear()

    def costs() -> Response:
        response = client.get("/v1/costs", params={"owner_id": BOB}, headers=AUTH)
        assert response.status_code == 200, response.text
        assert _leaks(response.text) == []
        return response

    alone = costs()
    assert [site["site_id"] for site in alone.json()["sites"]] == [bob["site"]]
    assert "alice-only-site" not in alone.text
    _register_bob_on_a(client, alice)  # watching it too, he sees the site and still nothing of Alice
    assert sorted(site["site_id"] for site in costs().json()["sites"]) == sorted([alice["site"], bob["site"]])
    assert _log_leaks(caplog) == []


# --- 5: shared data stays shared, private data stays private ---


def _titles(client: TestClient, watch_id: int, owner_id: str) -> tuple[list[str], dict]:
    response = client.get(f"/v1/watches/{watch_id}/vacancies", params={"owner_id": owner_id}, headers=AUTH)
    assert response.status_code == 200, response.text
    body = response.json()
    return sorted(vacancy["title"] for vacancy in body["vacancies"]), body


def test_each_watcher_gets_their_own_criteria(client: TestClient, world: dict) -> None:
    alice = world["alice"]
    bob_on_a = _register_bob_on_a(client, alice)

    # Bob's site status for site A shows his own watch only.
    status = client.get(f"/v1/sites/{alice['site']}", params={"owner_id": BOB}, headers=AUTH)
    assert status.status_code == 200, status.text
    assert status.json()["watch"]["watch_id"] == bob_on_a["watch"]
    assert status.json()["watch"]["criteria"] == BOB_CRITERIA.model_dump()
    assert _leaks(status.text) == []

    alice_titles, _ = _titles(client, alice["watch"], ALICE)
    bob_titles, bob_pull = _titles(client, bob_on_a["watch"], BOB)
    assert alice_titles and all("Working Student" in title for title in alice_titles)
    assert bob_titles == ["Research Assistant Machine Learning"]
    assert bob_pull["coverage"]["matched"] == 1
    assert _leaks(json.dumps(bob_pull)) == []

    # Alice changes her criteria: Bob's answer does not move.
    changed = client.patch(
        f"/v1/watches/{alice['watch']}",
        json={"owner_id": ALICE, "criteria": {"role_keywords": ["Engineer"]}},
        headers=AUTH,
    )
    assert changed.status_code == 200, changed.text
    assert _titles(client, bob_on_a["watch"], BOB)[1] == bob_pull
    assert _titles(client, alice["watch"], ALICE)[0] != alice_titles

    # Bob's change answers with his criteria only, and leaves Alice's as she set them.
    mine = client.patch(
        f"/v1/watches/{bob_on_a['watch']}",
        json={"owner_id": BOB, "criteria": {"role_keywords": ["Office"]}},
        headers=AUTH,
    )
    assert mine.json()["criteria"]["role_keywords"] == ["Office"]
    assert _leaks(mine.text) == []
    with connection() as conn:
        row = conn.execute("SELECT criteria FROM watches WHERE id = %s", (alice["watch"],)).fetchone()
    assert row["criteria"]["role_keywords"] == ["Engineer"]
