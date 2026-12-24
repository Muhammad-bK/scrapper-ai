"""Worker limits: at most a few tasks at once, never two for one site (ticket T-512, SDD 11.2)."""

import threading
import time
from collections.abc import Iterator

import psycopg
import pytest
from fixture_sites import fixture_recipe

import src.collect
import src.sample
from src import worker
from src.cli import main
from src.config import reset_settings_cache
from src.db import connection
from src.models import RecipeOrigin, TaskKind
from src.recipes import save_recipe
from src.sites import create_site
from src.tasks import claim, enqueue, get_task


def _add_site(name: str) -> int:
    return create_site(f"https://{name}.example.test/jobs", name, [f"{name}.example.test"])


def _wait_for(check: object, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return False


def _advisory_locks_here() -> int:
    with connection() as conn:
        return conn.execute(
            "SELECT count(*) AS n FROM pg_locks WHERE locktype = 'advisory'"
            " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
        ).fetchone()["n"]


@pytest.fixture
def workers(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    """A fresh database; set SCRAPER_WORKERS with setenv, then call reset_settings_cache."""
    yield monkeypatch
    reset_settings_cache()


class _HeldLock:
    """Holds `site_lock(site_id)` in a thread of its own until `let_go` is called."""

    def __init__(self, site_id: int) -> None:
        self._held = threading.Event()
        self._release = threading.Event()
        self.taken: bool | None = None
        self._thread = threading.Thread(target=self._hold, args=(site_id,))
        self._thread.start()
        assert self._held.wait(5)

    def _hold(self, site_id: int) -> None:
        with worker.site_lock(site_id) as taken:
            self.taken = taken
            self._held.set()
            self._release.wait(10)

    def let_go(self) -> None:
        self._release.set()
        self._thread.join(5)


class _Overlap:
    """A slow fake handler that records how many tasks run at the same moment."""

    def __init__(self, seconds: float = 0.3) -> None:
        self.seconds = seconds
        self.lock = threading.Lock()
        self.now = 0
        self.highest = 0
        self.spans: list[tuple[float, float]] = []

    def __call__(self, task: dict) -> dict:
        with self.lock:
            self.now += 1
            self.highest = max(self.highest, self.now)
        started = time.monotonic()
        time.sleep(self.seconds)
        with self.lock:
            self.now -= 1
            self.spans.append((started, time.monotonic()))
        return {"ok": True}


# --- Worker threads ---


@pytest.mark.parametrize(("value", "expected"), [("2", 2), ("1", 1), ("4", 4)])
def test_the_worker_count_follows_the_setting(workers: pytest.MonkeyPatch, value: str, expected: int) -> None:
    workers.setenv("SCRAPER_WORKERS", value)
    reset_settings_cache()

    threads, stop = worker.start_in_background()
    try:
        names = [thread.name for thread in threads]
        assert names == [f"scraper-worker-{n}" for n in range(1, expected + 1)] + ["scraper-scheduler"]
        assert all(thread.is_alive() for thread in threads)
    finally:
        worker.stop_background(threads, stop)
    assert not any(thread.is_alive() for thread in threads)


@pytest.mark.parametrize("value", ["0", "9", "-1"])
def test_a_worker_count_out_of_range_raises_at_start(workers: pytest.MonkeyPatch, value: str) -> None:
    workers.setenv("SCRAPER_WORKERS", value)
    reset_settings_cache()

    with pytest.raises(ValueError, match="SCRAPER_WORKERS must be between 1 and 4"):
        worker.start_in_background()
    assert not [t for t in threading.enumerate() if t.name.startswith("scraper-")]


# --- One site at a time ---


def test_a_second_site_lock_on_the_same_site_is_refused_until_the_first_ends(db: str) -> None:
    holder = _HeldLock(5)
    try:
        assert holder.taken is True
        with worker.site_lock(5) as taken:
            assert taken is False
    finally:
        holder.let_go()

    with worker.site_lock(5) as taken:
        assert taken is True
    assert _advisory_locks_here() == 0


def test_two_sites_can_be_locked_together(db: str) -> None:
    with worker.site_lock(5) as first, worker.site_lock(6) as second:
        assert first is True
        assert second is True
        assert _advisory_locks_here() == 2
    assert _advisory_locks_here() == 0


def test_a_task_whose_site_is_locked_elsewhere_goes_back_uncounted(
    db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran = []
    monkeypatch.setitem(worker.HANDLERS, "collect", lambda task: ran.append(task["id"]) or {})
    site_id = _add_site("one")
    task_id = enqueue(TaskKind.COLLECT, site_id)

    holder = _HeldLock(site_id)
    try:
        assert worker.work_once() is True
    finally:
        holder.let_go()

    task = get_task(task_id)
    assert ran == []
    assert task["state"] == "queued"
    assert task["attempts"] == 0
    assert claim() is None  # it waits 60 seconds before it can be claimed again
    assert _advisory_locks_here() == 0


def test_a_handler_that_raises_still_gives_back_the_lock(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(task: dict) -> dict:
        raise RuntimeError("boom")

    monkeypatch.setitem(worker.HANDLERS, "collect", broken)
    site_id = _add_site("one")
    task_id = enqueue(TaskKind.COLLECT, site_id)

    assert worker.work_once() is True

    assert get_task(task_id)["state"] == "failed"
    assert _advisory_locks_here() == 0
    with worker.site_lock(site_id) as taken:
        assert taken is True


# --- Two at most, one per site ---


def test_two_workers_run_at_most_two_tasks_at_once(workers: pytest.MonkeyPatch) -> None:
    workers.setenv("SCRAPER_WORKERS", "2")
    reset_settings_cache()
    overlap = _Overlap()
    workers.setitem(worker.HANDLERS, "collect", overlap)
    task_ids = [enqueue(TaskKind.COLLECT, _add_site(name)) for name in ("a", "b", "c", "d")]

    threads, stop = worker.start_in_background()
    try:
        assert _wait_for(lambda: all(get_task(t)["state"] == "done" for t in task_ids), 15)
    finally:
        worker.stop_background(threads, stop)

    assert overlap.highest == 2
    assert _advisory_locks_here() == 0


def test_two_tasks_for_one_site_never_overlap(workers: pytest.MonkeyPatch) -> None:
    workers.setenv("SCRAPER_WORKERS", "2")
    reset_settings_cache()
    overlap = _Overlap()
    workers.setitem(worker.HANDLERS, "collect", overlap)
    workers.setitem(worker.HANDLERS, "sample", overlap)
    site_id = _add_site("one")
    task_ids = [enqueue(TaskKind.COLLECT, site_id), enqueue(TaskKind.SAMPLE, site_id, {"version": 1})]

    def settled() -> bool:
        states = [get_task(t)["state"] for t in task_ids]
        return "running" not in states and "done" in states

    threads, stop = worker.start_in_background()
    try:
        # Two workers may claim both tasks at the same moment; the site lock then sends one back to
        # the queue for 60 seconds. Once the first is done, bring the delayed one forward.
        assert _wait_for(settled, 15)
        with connection() as conn:
            conn.execute("UPDATE tasks SET run_after = now() WHERE state = 'queued'")
        assert _wait_for(lambda: all(get_task(t)["state"] == "done" for t in task_ids), 15)
    finally:
        worker.stop_background(threads, stop)

    assert all(get_task(t)["attempts"] == 1 for t in task_ids)  # a put-back is not counted
    assert overlap.highest == 1
    (first_start, first_end), (second_start, _) = sorted(overlap.spans)
    assert first_end <= second_start
    assert _advisory_locks_here() == 0


# --- The loop survives a database error outside a task ---


def test_a_database_error_outside_a_task_does_not_end_the_worker(
    db: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setitem(worker.HANDLERS, "collect", lambda task: {"ok": True})
    task_id = enqueue(TaskKind.COLLECT, _add_site("one"))
    real_requeue = worker.requeue_expired
    failures = {"left": 2}

    def flaky_requeue() -> int:
        if failures["left"]:
            failures["left"] -= 1
            raise psycopg.OperationalError("server closed the connection token=abc")
        return real_requeue()

    monkeypatch.setattr(worker, "requeue_expired", flaky_requeue)
    stop = threading.Event()
    thread = threading.Thread(target=worker.run_forever, args=(stop, 0.05, 0.05))
    with caplog.at_level("ERROR", logger="scraper.worker"):
        thread.start()
        try:
            assert _wait_for(lambda: get_task(task_id)["state"] == "done", 5)
            assert thread.is_alive()
        finally:
            stop.set()
            thread.join(5)

    assert not thread.is_alive()
    assert failures["left"] == 0
    assert "server closed the connection" in caplog.text
    assert "abc" not in caplog.text


def test_another_error_outside_a_task_is_not_hidden(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def bug() -> int:
        raise TypeError("a bug, not a database error")

    monkeypatch.setattr(worker, "requeue_expired", bug)
    with pytest.raises(TypeError):
        worker.run_forever(threading.Event(), 0.05, 0.05)


# --- Operator commands ---


@pytest.fixture
def cli(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    monkeypatch.setenv("SCRAPER_CONTACT", "ops@example.test")
    reset_settings_cache()

    def no_fetch(*args: object) -> None:
        raise AssertionError("a busy site must not be fetched")

    monkeypatch.setattr(src.collect, "LiveFetcher", no_fetch)
    monkeypatch.setattr(src.sample, "LiveFetcher", no_fetch)
    yield monkeypatch
    reset_settings_cache()


def test_collect_refuses_a_busy_site(cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    site_id = _add_site("one")

    holder = _HeldLock(site_id)
    try:
        code = main(["collect", "--site", str(site_id)])
    finally:
        holder.let_go()

    out, err = capsys.readouterr()
    assert code == 1
    assert err.strip() == "error: this site is busy, try again in a minute"
    assert _advisory_locks_here() == 0


def test_sample_refuses_a_busy_site(cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    recipe = fixture_recipe("simple_html")
    site_id = create_site(recipe.start_urls[0], "Example", ["careers.example.test"])
    version = save_recipe(site_id, recipe, RecipeOrigin.HAND)["version"]

    holder = _HeldLock(site_id)
    try:
        code = main(["sample", "--site", str(site_id), "--version", str(version)])
    finally:
        holder.let_go()

    _, err = capsys.readouterr()
    assert code == 1
    assert err.strip() == "error: this site is busy, try again in a minute"
    assert _advisory_locks_here() == 0
