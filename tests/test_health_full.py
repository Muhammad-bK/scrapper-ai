"""The full health call: database, scheduler and queue (ticket T-607, SDD 15; OPS-5, REL-2)."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from fastapi.testclient import TestClient

import src.status
from src.api import app
from src.config import reset_settings_cache
from src.db import connection
from src.migrate import migration_files
from src.models import Criteria, SiteState, TaskKind
from src.scheduler import write_heartbeat
from src.sites import create_site, create_watch, set_site_state, set_stop_all
from src.status import full_health
from src.tasks import claim, enqueue

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture(autouse=True)
def settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", TOKEN)
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "true")
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture
def now(db: str) -> datetime:
    """The moment the call is made, with a heartbeat 10 seconds old."""
    moment = datetime.now(UTC)
    write_heartbeat(moment - timedelta(seconds=10))
    return moment


def _disable_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "false")
    reset_settings_cache()


def _site(number: int = 1) -> int:
    return create_site(f"https://site{number}.example.test/jobs", "Nameful Employer", [])


def _set_next_run(site_id: int, when: datetime) -> None:
    with connection() as conn:
        conn.execute(
            "UPDATE sites SET state = %s, next_run_at = %s WHERE id = %s",
            (SiteState.ACTIVE, when, site_id),
        )


def _waiting_task(now: datetime, waited: timedelta) -> None:
    task_id = enqueue(TaskKind.COLLECT, _site())
    with connection() as conn:
        conn.execute("UPDATE tasks SET created_at = %s WHERE id = %s", (now - waited, task_id))


def test_a_fresh_database_with_a_new_heartbeat_is_ok(now: datetime) -> None:
    health = full_health(now)
    assert health["status"] == "ok"
    assert health["problems"] == []
    assert health["database"] is True
    assert health["worker_enabled"] is True
    assert health["heartbeat_age_seconds"] == 10
    assert health["migrations"] == len(migration_files())
    assert (health["queued_tasks"], health["running_tasks"], health["oldest_queued_seconds"]) == (0, 0, None)
    assert (health["sites_needing_attention"], health["sites_overdue"]) == (0, 0)
    assert health["stop_all"] is False


def test_an_old_heartbeat_is_degraded(now: datetime) -> None:
    write_heartbeat(now - timedelta(seconds=300))
    health = full_health(now)
    assert health["status"] == "degraded"
    assert health["problems"] == ["The scheduler has not reported for 5 minutes."]
    assert health["heartbeat_age_seconds"] == 300


def test_no_heartbeat_matters_only_with_the_worker(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    health = full_health(datetime.now(UTC))
    assert health["status"] == "degraded"
    assert health["heartbeat_age_seconds"] is None
    assert health["problems"] == ["The scheduler has never reported."]

    _disable_worker(monkeypatch)
    health = full_health(datetime.now(UTC))
    assert (health["status"], health["worker_enabled"], health["problems"]) == ("ok", False, [])


def test_a_long_waiting_task_is_degraded_unless_all_is_stopped(now: datetime) -> None:
    _waiting_task(now, timedelta(hours=2))
    health = full_health(now)
    assert health["status"] == "degraded"
    assert health["oldest_queued_seconds"] == 7200
    assert health["problems"] == ["The oldest queued task has waited 120 minutes."]

    set_stop_all(True)
    health = full_health(now)
    assert (health["status"], health["stop_all"], health["problems"]) == ("ok", True, [])


def test_an_overdue_site_is_degraded_unless_all_is_stopped(now: datetime) -> None:
    _set_next_run(_site(), now - timedelta(days=2))
    health = full_health(now)
    assert health["status"] == "degraded"
    assert health["sites_overdue"] == 1
    assert health["problems"] == ["1 site is overdue."]

    set_stop_all(True)
    health = full_health(now)
    assert (health["status"], health["sites_overdue"], health["problems"]) == ("ok", 1, [])


def test_a_site_that_needs_attention_is_counted_only(now: datetime) -> None:
    set_site_state(_site(), SiteState.NEEDS_ATTENTION)
    health = full_health(now)
    assert health["sites_needing_attention"] == 1
    assert health["status"] == "ok"


def test_queued_and_running_tasks_are_counted(now: datetime) -> None:
    for number in (1, 2, 3):
        enqueue(TaskKind.COLLECT, _site(number))
    assert claim() is not None
    health = full_health(now)
    assert (health["queued_tasks"], health["running_tasks"]) == (2, 1)


def test_the_route_needs_a_token_and_names_nobody(now: datetime) -> None:
    site_id = _site()
    create_watch(site_id, "owner-marker", Criteria(role_keywords=["Working Student"]))
    enqueue(TaskKind.COLLECT, site_id)
    client = TestClient(app)  # no lifespan: no worker

    assert client.get("/v1/health/full").status_code == 401
    response = client.get("/v1/health/full", headers=AUTH)

    assert response.status_code == 200, response.text
    assert response.json()["queued_tasks"] == 1
    for word in ("Nameful", "owner-marker", "example.test", "Working Student"):
        assert word not in response.text


def _refused(*args: object, **kwargs: object) -> None:
    raise psycopg.OperationalError("connection refused")


def test_an_unreachable_database_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(src.status, "connection", _refused)
    response = TestClient(app).get("/v1/health/full", headers=AUTH)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "status": "down",
        "problems": ["The database cannot be reached."],
        "database": False,
        "migrations": 0,
        "worker_enabled": False,
        "heartbeat_age_seconds": None,
        "queued_tasks": 0,
        "running_tasks": 0,
        "oldest_queued_seconds": None,
        "stop_all": False,
        "sites_needing_attention": 0,
        "sites_overdue": 0,
        "version": "",
    }


def test_a_closed_port_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    """A real connection failure, not a patched one. Nothing listens on port 1."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody@127.0.0.1:1/nothing?connect_timeout=2")
    reset_settings_cache()
    health = full_health(datetime.now(UTC))
    assert (health["status"], health["database"]) == ("down", False)
