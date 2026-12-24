"""The scheduler (ticket T-502, SDD 11.3). Every test passes `now`; none waits on a real clock."""

import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import src.collect
from src import scheduler, worker
from src.api import app
from src.collect import collect_site
from src.config import reset_settings_cache
from src.db import connection
from src.fetch import RecordedFetcher
from src.models import Criteria, RecipeOrigin, SiteState, TaskKind
from src.recipes import decide_recipe, save_recipe
from src.runs import get_run
from src.scheduler import due_sites, schedule_next, site_interval, tick, write_heartbeat
from src.sites import create_site, create_watch, set_site_state
from src.tasks import claim, complete, enqueue, get_task, open_task
from tests.fixture_sites import fixture_fetcher, fixture_recipe

HOST = "careers.example.test"
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
PAST = NOW - timedelta(minutes=1)


def bare_site(name: str = "one") -> int:
    """A registered site with no recipe and no watch."""
    return create_site(f"https://{name}.example.test/jobs", name, [f"{name}.example.test"])


def ready_site(*, watch: bool = True, recipe: bool = True) -> int:
    """An active site on the simple_html fixture, with an approved recipe and one active watch."""
    fixture = fixture_recipe("simple_html")
    site_id = create_site(fixture.start_urls[0], "Example Orbit Labs", [HOST])
    if recipe:
        row = save_recipe(site_id, fixture, RecipeOrigin.HAND)
        decide_recipe(site_id, row["version"], True, "owner-1")
    else:
        set_site_state(site_id, SiteState.ACTIVE)
    if watch:
        create_watch(site_id, "owner-1", Criteria())
    return site_id


def add_watch(site_id: int, owner: str, interval: int | None, status: str = "active") -> None:
    create_watch(site_id, owner, Criteria())
    with connection() as conn:
        conn.execute(
            "UPDATE watches SET interval_seconds = %s, status = %s WHERE site_id = %s AND owner_id = %s",
            (interval, status, site_id, owner),
        )


def set_site(site_id: int, column: str, value: object) -> None:
    assert column in {"next_run_at", "stopped", "state", "interval_seconds"}
    with connection() as conn:
        conn.execute(f"UPDATE sites SET {column} = %s WHERE id = %s", (value, site_id))


def site_row(site_id: int) -> dict:
    with connection() as conn:
        return conn.execute("SELECT * FROM sites WHERE id = %s", (site_id,)).fetchone()


def collect_tasks(site_id: int) -> list[dict]:
    with connection() as conn:
        return conn.execute(
            "SELECT * FROM tasks WHERE site_id = %s AND kind = 'collect' ORDER BY id", (site_id,)
        ).fetchall()


# --- site_interval ---


def test_no_watch_interval_gives_the_default(db: str) -> None:
    site_id = bare_site()
    add_watch(site_id, "a", None)
    assert site_interval(site_id) == 21_600


def test_the_shortest_active_watch_interval_wins(db: str) -> None:
    site_id = bare_site()
    add_watch(site_id, "a", 86_400)
    add_watch(site_id, "b", 7_200)
    add_watch(site_id, "c", None)
    assert site_interval(site_id) == 7_200


def test_a_paused_watch_interval_is_ignored(db: str) -> None:
    site_id = bare_site()
    add_watch(site_id, "a", 86_400)
    add_watch(site_id, "b", 3_600, status="paused")
    assert site_interval(site_id) == 86_400


def test_the_default_is_kept_between_one_hour_and_seven_days(
    db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    site_id = bare_site()
    monkeypatch.setenv("SCRAPER_DEFAULT_INTERVAL_SECONDS", "60")
    reset_settings_cache()
    assert site_interval(site_id) == 3_600
    monkeypatch.setenv("SCRAPER_DEFAULT_INTERVAL_SECONDS", "9999999")
    reset_settings_cache()
    assert site_interval(site_id) == 604_800


# --- schedule_next ---


def test_schedule_next_on_an_active_site_adds_the_interval(db: str) -> None:
    site_id = ready_site(watch=False)
    add_watch(site_id, "a", 7_200)

    assert schedule_next(site_id, NOW) == NOW + timedelta(hours=2)

    row = site_row(site_id)
    assert row["next_run_at"] == NOW + timedelta(hours=2)
    assert row["interval_seconds"] == 7_200


def test_schedule_next_on_a_site_that_needs_attention_waits_a_day(db: str) -> None:
    site_id = ready_site(watch=False)
    add_watch(site_id, "a", 7_200)
    set_site_state(site_id, SiteState.NEEDS_ATTENTION, "three failed runs")

    assert schedule_next(site_id, NOW) == NOW + timedelta(hours=24)
    assert site_row(site_id)["next_run_at"] == NOW + timedelta(hours=24)


def test_schedule_next_on_a_missing_site_raises(db: str) -> None:
    with pytest.raises(ValueError, match="site not found"):
        schedule_next(999, NOW)


# --- due_sites ---


def test_a_ready_site_with_a_past_run_time_is_due(db: str) -> None:
    site_id = ready_site()
    set_site(site_id, "next_run_at", PAST)
    assert due_sites(NOW) == [site_id]


def test_a_site_never_run_is_due_and_comes_first(db: str) -> None:
    older = ready_site()
    set_site(older, "next_run_at", PAST)
    fixture = fixture_recipe("simple_html")
    never = create_site("https://two.example.test/jobs", "Two", [HOST])
    row = save_recipe(never, fixture, RecipeOrigin.HAND)
    decide_recipe(never, row["version"], True, "owner-1")
    create_watch(never, "owner-1", Criteria())
    set_site(never, "next_run_at", None)  # approval sets it to the real now(); null means never scheduled

    assert due_sites(NOW) == [never, older]


def test_a_site_that_needs_attention_is_due(db: str) -> None:
    site_id = ready_site()
    set_site_state(site_id, SiteState.NEEDS_ATTENTION, "three failed runs")
    set_site(site_id, "next_run_at", PAST)
    assert due_sites(NOW) == [site_id]


def test_a_site_whose_run_time_is_now_is_due(db: str) -> None:
    site_id = ready_site()
    set_site(site_id, "next_run_at", NOW)
    assert due_sites(NOW) == [site_id]


def test_a_future_run_time_is_not_due(db: str) -> None:
    site_id = ready_site()
    set_site(site_id, "next_run_at", NOW + timedelta(seconds=1))
    assert due_sites(NOW) == []


@pytest.mark.parametrize("state", ["paused", "registered", "awaiting_approval", "unsupported", "retired"])
def test_a_site_in_another_state_is_not_due(db: str, state: str) -> None:
    site_id = ready_site()
    set_site(site_id, "next_run_at", PAST)
    set_site_state(site_id, SiteState(state))
    assert due_sites(NOW) == []


def test_a_stopped_site_is_not_due(db: str) -> None:
    site_id = ready_site()
    set_site(site_id, "next_run_at", PAST)
    set_site(site_id, "stopped", True)
    assert due_sites(NOW) == []


def test_nothing_is_due_while_the_service_wide_stop_is_on(db: str) -> None:
    site_id = ready_site()
    set_site(site_id, "next_run_at", PAST)
    with connection() as conn:
        conn.execute("UPDATE service_state SET value = 'true'::jsonb WHERE key = 'stop_all'")
    assert due_sites(NOW) == []


def test_a_site_with_no_active_watch_is_not_due(db: str) -> None:
    site_id = ready_site(watch=False)
    add_watch(site_id, "a", None, status="paused")
    set_site(site_id, "next_run_at", PAST)
    assert due_sites(NOW) == []


def test_a_site_with_no_active_recipe_is_not_due(db: str) -> None:
    site_id = ready_site(recipe=False)
    set_site(site_id, "next_run_at", PAST)
    assert due_sites(NOW) == []


@pytest.mark.parametrize("running", [False, True])
def test_a_site_with_an_open_collect_task_is_not_due(db: str, running: bool) -> None:
    site_id = ready_site()
    set_site(site_id, "next_run_at", PAST)
    enqueue(TaskKind.COLLECT, site_id)
    if running:
        assert claim() is not None
    assert due_sites(NOW) == []


def test_a_finished_collect_task_does_not_block(db: str) -> None:
    site_id = ready_site()
    set_site(site_id, "next_run_at", PAST)
    complete(enqueue(TaskKind.COLLECT, site_id), {"run_id": 1})
    assert due_sites(NOW) == [site_id]


# --- tick and the heartbeat ---


def test_tick_queues_one_task_per_due_site_and_then_none(db: str) -> None:
    site_id = ready_site()
    set_site(site_id, "next_run_at", PAST)

    assert tick(NOW) == 1
    assert tick(NOW) == 0

    tasks = collect_tasks(site_id)
    assert len(tasks) == 1
    assert tasks[0]["state"] == "queued"


def test_tick_queues_nothing_for_a_site_that_is_not_due(db: str) -> None:
    site_id = ready_site()
    set_site(site_id, "next_run_at", NOW + timedelta(hours=1))
    assert tick(NOW) == 0
    assert collect_tasks(site_id) == []


def heartbeat() -> object:
    with connection() as conn:
        row = conn.execute("SELECT value FROM service_state WHERE key = 'worker_heartbeat'").fetchone()
    return None if row is None else row["value"]


def test_tick_writes_the_heartbeat(db: str) -> None:
    assert heartbeat() is None
    tick(NOW)
    assert heartbeat() == NOW.isoformat()
    later = NOW + timedelta(seconds=30)
    tick(later)
    assert heartbeat() == later.isoformat()


def test_write_heartbeat_stores_an_iso_string(db: str) -> None:
    write_heartbeat(NOW)
    assert datetime.fromisoformat(heartbeat()) == NOW


# --- collect_site sets the next run ---


def test_collect_site_moves_the_next_run_by_the_interval(db: str) -> None:
    site_id = ready_site(watch=False)
    add_watch(site_id, "a", 7_200)
    run_id = collect_site(site_id, fixture_fetcher("simple_html"), now=NOW)

    assert get_run(run_id)["outcome"] == "results"
    assert site_row(site_id)["next_run_at"] == NOW + timedelta(seconds=7_200)


def test_a_skipped_run_still_moves_the_next_run(db: str) -> None:
    site_id = ready_site()
    set_site(site_id, "next_run_at", PAST)
    set_site(site_id, "stopped", True)

    run_id = collect_site(site_id, fixture_fetcher("simple_html"), now=NOW)

    assert get_run(run_id)["outcome"] == "skipped"
    assert site_row(site_id)["next_run_at"] == NOW + timedelta(seconds=21_600)


def test_a_run_that_raises_still_moves_the_next_run(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    site_id = ready_site()

    def broken(*args: object) -> object:
        raise RuntimeError("boom")

    monkeypatch.setattr(src.collect, "list_pass", broken)
    with pytest.raises(RuntimeError, match="boom"):
        collect_site(site_id, fixture_fetcher("simple_html"), now=NOW)

    assert site_row(site_id)["next_run_at"] == NOW + timedelta(seconds=21_600)


# --- run_scheduler ---


def test_run_scheduler_returns_when_stopped(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    stop = threading.Event()
    calls = []

    def fake_tick() -> int:
        calls.append(1)
        stop.set()  # the stop arrives while the loop would otherwise wait an hour
        return 0

    monkeypatch.setattr(scheduler, "tick", fake_tick)
    started = time.monotonic()

    scheduler.run_scheduler(stop, every_seconds=3_600)

    assert calls == [1]
    assert time.monotonic() - started < 3


def test_run_scheduler_with_the_stop_already_set_does_not_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    monkeypatch.setattr(scheduler, "tick", lambda: calls.append(1) or 0)
    stop = threading.Event()
    stop.set()

    scheduler.run_scheduler(stop, every_seconds=3_600)

    assert calls == []


def test_a_tick_that_raises_once_does_not_end_the_loop(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    stop = threading.Event()
    calls = []

    def flaky_tick() -> int:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom token=abc")
        if len(calls) == 3:
            stop.set()
        return 0

    monkeypatch.setattr(scheduler, "tick", flaky_tick)
    with caplog.at_level("ERROR", logger="scraper.scheduler"):
        scheduler.run_scheduler(stop, every_seconds=0)

    assert len(calls) == 3
    assert "boom" in caplog.text
    assert "abc" not in caplog.text


# --- the worker starts the scheduler ---


@pytest.fixture
def service(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", "test-token")
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "true")
    reset_settings_cache()
    yield monkeypatch
    reset_settings_cache()


def test_the_service_starts_a_scheduler_thread(service: pytest.MonkeyPatch) -> None:
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        names = [thread.name for thread in threading.enumerate()]
        assert "scraper-scheduler" in names
    assert "scraper-scheduler" not in [thread.name for thread in threading.enumerate()]


def test_start_in_background_returns_the_scheduler_thread(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    ticked = threading.Event()
    monkeypatch.setattr(scheduler, "tick", lambda: ticked.set() or 0)

    threads, stop = worker.start_in_background()
    try:
        assert "scraper-scheduler" in [thread.name for thread in threads]
        assert ticked.wait(3)
    finally:
        worker.stop_background(threads, stop)
    assert not any(thread.is_alive() for thread in threads)


# --- end to end ---


def test_a_due_site_is_collected_by_one_tick_and_one_work_once(
    db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    site_id = ready_site()
    set_site(site_id, "next_run_at", PAST)

    def stand_in(site: int, hosts: list[str], budget: object) -> RecordedFetcher:
        return fixture_fetcher("simple_html", budget)

    monkeypatch.setattr(src.collect, "LiveFetcher", stand_in)

    assert tick(NOW) == 1
    task_id = open_task(site_id, TaskKind.COLLECT)["id"]
    assert worker.work_once() is True

    task = get_task(task_id)
    assert task["state"] == "done", task["error"]
    run = get_run(task["result"]["run_id"])
    assert run["site_id"] == site_id
    assert run["outcome"] == "results"
    next_run = site_row(site_id)["next_run_at"]
    assert next_run > PAST
    assert next_run > datetime.now(UTC) + timedelta(hours=5)
    assert due_sites(NOW) == []
