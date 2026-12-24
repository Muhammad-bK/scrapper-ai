"""The worker (ticket T-212, SDD 11.2)."""

import threading
import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from fixture_sites import fixture_fetcher, fixture_recipe
from psycopg.types.json import Jsonb

import src.sample
from src import worker
from src.api import app
from src.config import reset_settings_cache
from src.db import connection
from src.fetch import RecordedFetcher
from src.models import RecipeOrigin, TaskKind
from src.recipes import get_recipe, save_recipe
from src.sites import create_site
from src.tasks import claim, enqueue, get_task

HOST = "careers.example.test"


def _add_site(name: str = "one") -> int:
    return create_site(f"https://{name}.example.test/jobs", name, [f"{name}.example.test"])


def _wait_for(check: object, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return False


def _scraper_threads(prefix: str = "scraper-") -> list[str]:
    return [thread.name for thread in threading.enumerate() if thread.name.startswith(prefix)]


def test_an_empty_queue_gives_false(db: str) -> None:
    assert worker.work_once() is False


def test_a_task_runs_and_its_result_is_stored(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []

    def fake(task: dict) -> dict:
        seen.append(task["id"])
        return {"run_id": 7}

    monkeypatch.setitem(worker.HANDLERS, "collect", fake)
    task_id = enqueue(TaskKind.COLLECT, _add_site())

    assert worker.work_once() is True

    task = get_task(task_id)
    assert seen == [task_id]
    assert task["state"] == "done"
    assert task["result"] == {"run_id": 7}
    assert task["finished_at"] is not None


@pytest.mark.parametrize("state", ["paused", "retired", "registered"])
def test_a_collect_task_for_a_site_that_is_not_collected_does_nothing(
    db: str, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    ran: list[int] = []
    monkeypatch.setattr(worker, "collect_site", lambda site_id: ran.append(site_id) or 1)
    site_id = _add_site()
    with connection() as conn:
        conn.execute("UPDATE sites SET state = %s WHERE id = %s", (state, site_id))
    task_id = enqueue(TaskKind.COLLECT, site_id)

    assert worker.work_once() is True

    assert ran == []
    task = get_task(task_id)
    assert task["state"] == "done"
    assert task["result"] == {"skipped": f"the site is {state}"}


@pytest.mark.parametrize("state", ["active", "needs_attention"])
def test_a_collect_task_for_a_collected_site_runs(
    db: str, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    ran: list[int] = []
    monkeypatch.setattr(worker, "collect_site", lambda site_id: ran.append(site_id) or 5)
    site_id = _add_site()
    with connection() as conn:
        conn.execute("UPDATE sites SET state = %s WHERE id = %s", (state, site_id))
    task_id = enqueue(TaskKind.COLLECT, site_id)

    assert worker.work_once() is True

    assert ran == [site_id]
    assert get_task(task_id)["result"] == {"run_id": 5}


def test_a_failing_task_is_stored_scrubbed_and_the_worker_goes_on(
    db: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(task: dict) -> dict:
        raise RuntimeError("boom token=abc")

    monkeypatch.setitem(worker.HANDLERS, "collect", broken)
    task_id = enqueue(TaskKind.COLLECT, _add_site())

    with caplog.at_level("ERROR", logger="scraper.worker"):
        assert worker.work_once() is True

    task = get_task(task_id)
    assert task["state"] == "failed"
    assert "boom" in task["error"]
    assert "abc" not in task["error"]
    assert "boom" in caplog.text
    assert "abc" not in caplog.text


def test_an_unknown_kind_fails_with_its_name(db: str) -> None:
    site_id = _add_site()
    with connection() as conn:
        # The schema allows only the known kinds, so this throwaway database drops that check.
        conn.execute("ALTER TABLE tasks DROP CONSTRAINT tasks_kind_check")
        task_id = conn.execute(
            "INSERT INTO tasks (kind, site_id, payload) VALUES ('polish', %s, %s) RETURNING id",
            (site_id, Jsonb({})),
        ).fetchone()["id"]

    assert worker.work_once() is True

    task = get_task(task_id)
    assert task["state"] == "failed"
    assert "unknown task kind: polish" in task["error"]


def test_run_task_without_a_handler_raises() -> None:
    with pytest.raises(ValueError, match="unknown task kind: polish"):
        worker.run_task({"id": 1, "kind": "polish", "site_id": None, "payload": {}})


def test_run_forever_returns_when_stopped(db: str) -> None:
    stop = threading.Event()
    threading.Timer(0.2, stop.set).start()
    started = time.monotonic()

    worker.run_forever(stop, idle_seconds=0.05)

    assert stop.is_set()
    assert time.monotonic() - started < 3


def test_start_in_background_runs_a_queued_task(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(worker.HANDLERS, "collect", lambda task: {"run_id": 1})
    task_id = enqueue(TaskKind.COLLECT, _add_site())

    threads, stop = worker.start_in_background()
    try:
        names = [thread.name for thread in threads]
        assert names == ["scraper-worker-1", "scraper-worker-2", "scraper-scheduler"]
        assert all(thread.daemon for thread in threads)
        assert _wait_for(lambda: get_task(task_id)["state"] == "done", 3)
    finally:
        worker.stop_background(threads, stop)
    assert not any(thread.is_alive() for thread in threads)


def test_a_busy_site_puts_the_task_back(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = []
    monkeypatch.setitem(worker.HANDLERS, "collect", lambda task: ran.append(task["id"]) or {"run_id": 1})
    site_id = _add_site()
    task_id = enqueue(TaskKind.COLLECT, site_id)

    with worker.site_lock(site_id) as taken:
        assert taken is True
        assert worker.work_once() is True

    task = get_task(task_id)
    assert ran == []
    assert task["state"] == "queued"
    assert task["attempts"] == 0
    assert claim() is None  # back in the queue for 60 seconds


def test_the_site_lock_is_given_back_after_a_failure(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(task: dict) -> dict:
        raise RuntimeError("boom")

    monkeypatch.setitem(worker.HANDLERS, "collect", broken)
    site_id = _add_site()
    enqueue(TaskKind.COLLECT, site_id)

    assert worker.work_once() is True

    with worker.site_lock(site_id) as taken:
        assert taken is True
    with connection() as conn:
        held = conn.execute("SELECT count(*) AS n FROM pg_locks WHERE locktype = 'advisory'").fetchone()
    assert held["n"] == 0


def test_a_sample_task_end_to_end(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    recipe = fixture_recipe("simple_html")
    site_id = create_site(recipe.start_urls[0], "Example", [HOST])
    row = save_recipe(site_id, recipe, RecipeOrigin.HAND)

    def stand_in(site: int, hosts: list[str], budget: object) -> RecordedFetcher:
        return fixture_fetcher("simple_html", budget)

    monkeypatch.setattr(src.sample, "LiveFetcher", stand_in)
    task_id = enqueue(TaskKind.SAMPLE, site_id, {"version": row["version"]})

    assert worker.work_once() is True

    task = get_task(task_id)
    assert task["state"] == "done", task["error"]
    assert task["result"] == {"version": row["version"], "jobs": 5}
    assert get_recipe(site_id, row["version"])["sample"] is not None


@pytest.fixture
def service(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", "test-token")
    yield monkeypatch
    reset_settings_cache()


def test_the_service_starts_no_worker_when_switched_off(service: pytest.MonkeyPatch) -> None:
    service.setenv("SCRAPER_RUN_WORKER", "false")
    reset_settings_cache()

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert _scraper_threads() == []
    assert _scraper_threads() == []


def test_the_service_starts_and_stops_the_worker(service: pytest.MonkeyPatch) -> None:
    service.setenv("SCRAPER_RUN_WORKER", "true")
    reset_settings_cache()

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert _scraper_threads("scraper-worker")
    assert _scraper_threads() == []
