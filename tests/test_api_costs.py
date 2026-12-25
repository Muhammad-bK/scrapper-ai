"""AI cost per site and for the month (ticket T-606, SDD 15; OPS-4, SET-10, CST-1). No AI call is made."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from src.api import app
from src.budget import create_attempt
from src.config import get_settings, reset_settings_cache
from src.db import connection
from src.models import AttemptKind, Criteria
from src.sites import create_site, create_watch

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", TOKEN)
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "false")
    for name in ("AI_CAP_ATTEMPT_USD", "AI_CAP_SITE_MONTH_USD", "AI_CAP_TOTAL_MONTH_USD"):
        monkeypatch.delenv(name, raising=False)
    reset_settings_cache()
    with TestClient(app) as test_client:
        yield test_client
    reset_settings_cache()


def _call(attempt_id: int, site_id: int, status: str, reserved: str, cost: str | None,
          at: datetime | None = None) -> None:
    with connection() as conn:
        conn.execute(
            "INSERT INTO ai_calls (attempt_id, site_id, purpose, provider, model, reserved_usd, cost_usd,"
            " status, created_at) VALUES (%s, %s, 'setup', 'fake', 'test-model', %s, %s, %s,"
            " COALESCE(%s, now()))",
            (attempt_id, site_id, Decimal(reserved), None if cost is None else Decimal(cost), status, at),
        )


def _last_month() -> datetime:
    return datetime.now(UTC).replace(day=1, hour=12) - timedelta(days=2)


@pytest.fixture
def sites(client: TestClient) -> dict[str, int]:
    """Two sites with AI calls and a third with none. `u1` watches all, `u2` only the second."""
    first = create_site("https://careers.example.test/jobs", "Alpha secret-name", [])
    second = create_site("https://jobs.example.test/open", "Beta", [])
    quiet = create_site("https://work.example.test/team", "Gamma", [])
    for site_id in (quiet, second, first):
        create_watch(site_id, "u1", Criteria())
    create_watch(second, "u2", Criteria())
    attempts = {
        site_id: create_attempt(site_id, AttemptKind.SETUP, Decimal("0.50"), "u1", None)
        for site_id in (first, second)
    }
    _call(attempts[first], first, "settled", "0.10", "0.0300")  # counts at cost
    _call(attempts[first], first, "reserved", "0.0200", None)  # at the reserved amount
    _call(attempts[first], first, "uncertain", "0.0050", None)  # at the reserved amount
    _call(attempts[first], first, "failed", "0.4000", None)  # at zero
    _call(attempts[first], first, "settled", "0.10", "0.0700", _last_month())
    _call(attempts[second], second, "settled", "0.10", "0.0100")
    return {"first": first, "second": second, "quiet": quiet}


def _costs(client: TestClient, owner_id: str = "u1", **params: str):
    return client.get("/v1/costs", params={"owner_id": owner_id, **params}, headers=AUTH)


def _by_site(body: dict) -> dict[int, tuple[Decimal, int, int]]:
    return {s["site_id"]: (Decimal(s["spent_usd"]), s["calls"], s["attempts"]) for s in body["sites"]}


def test_an_owner_sees_each_watched_site_with_its_sums(client: TestClient, sites: dict) -> None:
    response = _costs(client)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["month"] == datetime.now(UTC).strftime("%Y-%m")
    assert [s["name"] for s in body["sites"]] == ["Alpha secret-name", "Beta", "Gamma"]
    assert _by_site(body) == {
        sites["first"]: (Decimal("0.0550"), 4, 1),
        sites["second"]: (Decimal("0.0100"), 1, 1),
        sites["quiet"]: (Decimal(0), 0, 0),
    }


def test_another_owner_sees_only_their_site_and_the_same_total(client: TestClient, sites: dict) -> None:
    response = _costs(client, "u2")

    body = response.json()
    assert [s["site_id"] for s in body["sites"]] == [sites["second"]]
    assert "secret-name" not in response.text
    assert body["service_spent_usd"] == _costs(client).json()["service_spent_usd"] == "0.0650"


def test_last_month_is_shown_only_when_asked_for(client: TestClient, sites: dict) -> None:
    month = _last_month().strftime("%Y-%m")

    body = _costs(client, month=month).json()

    assert body["month"] == month
    assert _by_site(body)[sites["first"]][:2] == (Decimal("0.0700"), 1)
    assert body["service_spent_usd"] == "0.0700"


@pytest.mark.parametrize("month", ["2026-13", "2026-00", "december", "2026-1", "0000-01", "2026-12-01", ""])
def test_a_bad_month_is_refused(client: TestClient, month: str) -> None:
    response = _costs(client, month=month)

    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"


def test_the_last_month_there_is_can_be_asked_for(client: TestClient, sites: dict) -> None:
    assert _costs(client, month="9999-12").json()["service_spent_usd"] == "0.0000"


def test_the_caps_are_the_settings_and_money_is_a_string(client: TestClient, sites: dict) -> None:
    body = _costs(client).json()

    settings = get_settings()
    assert Decimal(body["attempt_cap_usd"]) == settings.ai_cap_attempt_usd
    assert Decimal(body["site_cap_usd"]) == settings.ai_cap_site_month_usd
    assert Decimal(body["service_cap_usd"]) == settings.ai_cap_total_month_usd
    money = [body[key] for key in body if key.endswith("_usd")] + [s["spent_usd"] for s in body["sites"]]
    assert all(isinstance(value, str) and len(value.partition(".")[2]) == 4 for value in money), money
