"""The written copy of the service interface and the code agree (ticket T-305, SDD 10.2, DEL-5, DEL-6)."""

import json
import re

import pytest
from fastapi.testclient import TestClient

from src.api import app
from src.config import PROJECT_ROOT, reset_settings_cache

CONTRACT_FILE = PROJECT_ROOT / "docs" / "openapi.json"
CHANGED = (
    "The interface changed. Run: uv run python -m src.cli export-openapi, "
    "then review the diff of docs/openapi.json."
)
# The keys of one vacancy in the example of SDD 10.2.
VACANCY_KEYS = {
    "site_id",
    "vacancy_key",
    "key_strength",
    "event",
    "status",
    "title",
    "url",
    "canonical_url",
    "company",
    "location",
    "description",
    "posting_id",
    "posted_at",
    "source_updated_at",
    "closes_at",
    "employment_type",
    "work_arrangement",
    "department",
    "pay",
    "language",
    "first_seen",
    "last_seen",
    "present_at_setup",
    "changed_fields",
    "recipe_version",
}


def _contract() -> dict:
    return json.loads(CONTRACT_FILE.read_text(encoding="utf-8"))


def _statuses_without_a_header(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], int]:
    """Call every route of the code with no header. A path part gets the dummy value 1."""
    # With a token configured, a refusal comes from the missing header. No database is reached.
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", "contract-test")
    reset_settings_cache()
    # Not used as a context manager, so the lifespan (migration and worker) does not run.
    client = TestClient(app)
    return {
        (method.upper(), path): client.request(method, re.sub(r"\{[^}]+\}", "1", path)).status_code
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    }


def test_contract_matches_code() -> None:
    assert _contract() == json.loads(json.dumps(app.openapi())), CHANGED


def test_every_v1_route_needs_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    statuses = {
        route: status
        for route, status in _statuses_without_a_header(monkeypatch).items()
        if route[1].startswith("/v1")
    }
    assert statuses
    assert {route: status for route, status in statuses.items() if status != 401} == {}


def test_health_is_open(monkeypatch: pytest.MonkeyPatch) -> None:
    statuses = _statuses_without_a_header(monkeypatch)
    assert {route: status for route, status in statuses.items() if status != 401} == {
        ("GET", "/health"): 200
    }


def test_pull_shape() -> None:
    assert set(_contract()["components"]["schemas"]["VacancyOut"]["properties"]) == VACANCY_KEYS


def test_register_route() -> None:
    contract = _contract()
    operation = contract["paths"]["/v1/sites"]["post"]
    for status in ("200", "201"):
        schema = operation["responses"][status]["content"]["application/json"]["schema"]
        assert schema == {"$ref": "#/components/schemas/RegisterSiteOut"}
    assert set(contract["components"]["schemas"]["RegisterSiteOut"]["properties"]) == {
        "site_id", "watch_id", "site_state", "state_reason", "already_known", "task_id",
    }  # fmt: skip


def test_rollback_routes() -> None:
    contract = _contract()
    paths, schemas = contract["paths"], contract["components"]["schemas"]
    for operation, name in (
        (paths["/v1/sites/{site_id}/recipes"]["get"], "RecipeListOut"),
        (paths["/v1/sites/{site_id}/recipes/{version}/rollback"]["post"], "DecisionOut"),
    ):
        schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
        assert schema == {"$ref": f"#/components/schemas/{name}"}
    assert set(schemas["RecipeSummary"]["properties"]) == {
        "version", "state", "origin", "proven", "created_at", "decided_at",
    }  # fmt: skip


def test_held_back_route() -> None:
    contract = _contract()
    operation = contract["paths"]["/v1/watches/{watch_id}/held-back"]["get"]
    schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema == {"$ref": "#/components/schemas/HeldBackOut"}
    assert set(contract["components"]["schemas"]["HeldBackItem"]["properties"]) == {
        "title", "url", "location", "first_seen", "reason",
    }  # fmt: skip


def test_cost_route() -> None:
    contract = _contract()
    schemas = contract["components"]["schemas"]
    operation = contract["paths"]["/v1/costs"]["get"]
    schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema == {"$ref": "#/components/schemas/CostOut"}
    assert set(schemas["CostOut"]["properties"]) == {
        "month", "service_spent_usd", "service_cap_usd", "site_cap_usd", "attempt_cap_usd", "sites",
    }  # fmt: skip
    assert set(schemas["SiteCostOut"]["properties"]) == {"site_id", "name", "spent_usd", "calls", "attempts"}
    assert schemas["CostOut"]["properties"]["service_spent_usd"]["type"] == "string"


def test_setup_routes() -> None:
    contract = _contract()
    paths, schemas = contract["paths"], contract["components"]["schemas"]
    setup = paths["/v1/sites/{site_id}/setup"]
    for operation, status, name in (
        (setup["get"], "200", "SetupOfferOut"),
        (setup["post"], "202", "StartSetupOut"),
        (paths["/v1/sites/{site_id}/attempts/{attempt_id}"]["get"], "200", "AttemptOut"),
    ):
        schema = operation["responses"][status]["content"]["application/json"]["schema"]
        assert schema == {"$ref": f"#/components/schemas/{name}"}
    repair = paths["/v1/sites/{site_id}/repair"]["post"]
    schema = repair["responses"]["202"]["content"]["application/json"]["schema"]
    assert schema == {"$ref": "#/components/schemas/StartSetupOut"}
    body = repair["requestBody"]["content"]["application/json"]["schema"]
    assert body == {"$ref": "#/components/schemas/StartSetupRequest"}
    assert "mode" in schemas["SetupOfferOut"]["required"]
    assert set(schemas["StartSetupRequest"]["required"]) == {"owner_id", "max_cost_usd"}
    assert schemas["StartSetupRequest"]["additionalProperties"] is False
    assert set(schemas["AttemptOut"]["properties"]) == {
        "attempt_id", "site_id", "kind", "state", "max_cost_usd", "spent_usd", "calls", "fetches",
        "recipe_version", "report", "started_at", "finished_at",
    }  # fmt: skip


def test_kill_switch_routes() -> None:
    contract = _contract()
    paths, schemas = contract["paths"], contract["components"]["schemas"]
    for path, name in (
        ("/v1/sites/{site_id}/stop", "SiteSwitchOut"),
        ("/v1/sites/{site_id}/resume", "SiteSwitchOut"),
        ("/v1/stop-all", "StopAllOut"),
        ("/v1/resume-all", "StopAllOut"),
    ):
        operation = paths[path]["post"]
        schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
        assert schema == {"$ref": f"#/components/schemas/{name}"}
        assert ("requestBody" in operation) == ("{site_id}" in path)
    assert set(schemas["SiteSwitchOut"]["properties"]) == {"site_id", "stopped"}
    assert set(schemas["StopAllOut"]["properties"]) == {"stop_all"}


def test_owner_removal_route() -> None:
    contract = _contract()
    operation = contract["paths"]["/v1/owners/{owner_id}"]["delete"]
    schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema == {"$ref": "#/components/schemas/OwnerRemovedOut"}
    params = [p for p in operation["parameters"] if p["in"] == "path"]
    assert params[0]["schema"]["pattern"] == "^[A-Za-z0-9_-]{1,64}$"
    assert set(contract["components"]["schemas"]["OwnerRemovedOut"]["properties"]) == {
        "watches_deleted", "attempts_cleared", "recipes_cleared", "sites_retired",
    }  # fmt: skip


def test_watch_routes() -> None:
    contract = _contract()
    watch, schemas = contract["paths"]["/v1/watches/{watch_id}"], contract["components"]["schemas"]
    schema = watch["patch"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema == {"$ref": "#/components/schemas/WatchOut"}
    assert "content" not in watch["delete"]["responses"]["204"]
    params = [p for p in watch["delete"]["parameters"] if p["in"] != "header"]
    assert [(p["name"], p["in"], p["required"]) for p in params] == [
        ("watch_id", "path", True), ("owner_id", "query", True),
    ]  # fmt: skip
    assert set(schemas["UpdateWatchRequest"]["properties"]) == {
        "owner_id", "criteria", "interval_seconds", "clear_interval", "status",
    }  # fmt: skip
    assert schemas["UpdateWatchRequest"]["required"] == ["owner_id"]
    assert schemas["UpdateWatchRequest"]["additionalProperties"] is False
    assert set(schemas["WatchOut"]["properties"]) == {
        "watch_id", "site_id", "status", "criteria", "interval_seconds", "site_state",
        "site_interval_seconds", "cursor_reset",
    }  # fmt: skip


def test_status_routes() -> None:
    contract = _contract()
    paths, schemas = contract["paths"], contract["components"]["schemas"]
    for path, name, names in (
        ("/v1/sites", "SitesOut", ["owner_id"]),
        ("/v1/sites/{site_id}", "SiteStatusOut", ["site_id", "owner_id"]),
        ("/v1/sites/{site_id}/runs", "RunsOut", ["site_id", "owner_id", "limit"]),
    ):
        operation = paths[path]["get"]
        schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
        assert schema == {"$ref": f"#/components/schemas/{name}"}
        assert [p["name"] for p in operation["parameters"] if p["in"] != "header"] == names
    limit = paths["/v1/sites/{site_id}/runs"]["get"]["parameters"]
    limit_schema = next(p["schema"] for p in limit if p["name"] == "limit")
    assert (limit_schema["minimum"], limit_schema["maximum"], limit_schema["default"]) == (1, 100, 20)
    assert set(schemas["SiteStatusOut"]["properties"]) == {
        "site_id", "name", "url", "state", "state_reason", "stopped", "interval_seconds", "next_run_at",
        "overdue", "last_success_at", "consecutive_failures", "last_run", "active_recipe_version",
        "pending_recipe_version", "open_vacancies", "ai_spent_month_usd", "watch",
    }  # fmt: skip
    assert set(schemas["LastRunSummary"]["properties"]) == {
        "run_id", "finished_at", "outcome", "reason", "completeness", "seen_count", "site_count",
        "new_count", "changed_count", "closed_count",
    }  # fmt: skip
    assert set(schemas["WatchSummary"]["properties"]) == {
        "watch_id", "status", "criteria", "interval_seconds", "last_match_at", "suggest_pause",
    }  # fmt: skip


def test_health_full_route() -> None:
    contract = _contract()
    operation = contract["paths"]["/v1/health/full"]["get"]
    schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema == {"$ref": "#/components/schemas/HealthOut"}
    assert [p for p in operation.get("parameters", []) if p["in"] != "header"] == []
    health = contract["components"]["schemas"]["HealthOut"]
    assert set(health["properties"]) == {
        "status", "problems", "database", "migrations", "worker_enabled", "heartbeat_age_seconds",
        "queued_tasks", "running_tasks", "oldest_queued_seconds", "stop_all", "sites_needing_attention",
        "sites_overdue", "version",
    }  # fmt: skip
    assert health["properties"]["status"]["enum"] == ["ok", "degraded", "down"]
