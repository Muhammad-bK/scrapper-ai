"""The task queue (SDD 11.1)."""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from src.db import connection
from src.models import TaskKind
from src.tasks import claim, complete, enqueue, fail, get_task, release, requeue_expired


def _add_site(name: str = "one") -> int:
    with connection() as conn:
        row = conn.execute(
            "INSERT INTO sites (url, name, allowed_hosts) VALUES (%s, %s, %s) RETURNING id",
            (f"https://{name}.example.test/jobs", name, [f"{name}.example.test"]),
        ).fetchone()
    return row["id"]


def _expire_lease(task_id: int) -> None:
    with connection() as conn:
        conn.execute(
            "UPDATE tasks SET lease_until = now() - interval '1 second' WHERE id = %s", (task_id,)
        )


def test_enqueue_adds_a_queued_task(db: str) -> None:
    task_id = enqueue(TaskKind.COLLECT, _add_site(), {"reason": "test"})
    task = get_task(task_id)
    assert task["state"] == "queued"
    assert task["kind"] == "collect"
    assert task["payload"] == {"reason": "test"}
    assert task["attempts"] == 0


def test_get_task_of_an_unknown_id_is_none(db: str) -> None:
    assert get_task(12345) is None


def test_one_open_task_per_site_and_kind(db: str) -> None:
    site = _add_site()
    other = _add_site("two")
    assert enqueue(TaskKind.COLLECT, site) is not None
    assert enqueue(TaskKind.COLLECT, site) is None
    assert enqueue(TaskKind.SAMPLE, site) is not None
    assert enqueue(TaskKind.COLLECT, other) is not None


def test_claim_takes_the_oldest_due_task(db: str) -> None:
    now = datetime.now(UTC)
    enqueue(TaskKind.COLLECT, _add_site(), run_after=now - timedelta(minutes=1))
    older = enqueue(TaskKind.COLLECT, _add_site("two"), run_after=now - timedelta(minutes=5))
    task = claim()
    assert task["id"] == older
    assert task["state"] == "running"
    assert task["attempts"] == 1
    assert task["lease_until"] > now


def test_a_task_for_later_is_not_claimed(db: str) -> None:
    enqueue(TaskKind.COLLECT, _add_site(), run_after=datetime.now(UTC) + timedelta(hours=1))
    assert claim() is None


def test_a_site_with_a_running_task_is_skipped(db: str) -> None:
    site = _add_site()
    first = enqueue(TaskKind.COLLECT, site)
    enqueue(TaskKind.SAMPLE, site)
    other = enqueue(TaskKind.COLLECT, _add_site("two"))
    assert claim()["id"] == first
    assert claim()["id"] == other
    assert claim() is None


def test_claim_on_an_empty_queue_is_none(db: str) -> None:
    assert claim() is None


def test_complete_stores_the_result_and_frees_the_slot(db: str) -> None:
    site = _add_site()
    task_id = enqueue(TaskKind.COLLECT, site)
    claim()
    complete(task_id, {"jobs": 2})
    task = get_task(task_id)
    assert task["state"] == "done"
    assert task["result"] == {"jobs": 2}
    assert task["finished_at"] is not None
    assert task["lease_until"] is None
    assert enqueue(TaskKind.COLLECT, site) is not None


def test_fail_stores_a_scrubbed_error(db: str) -> None:
    task_id = enqueue(TaskKind.COLLECT, _add_site())
    claim()
    fail(task_id, "request refused: token=abc")
    task = get_task(task_id)
    assert task["state"] == "failed"
    assert "request refused" in task["error"]
    assert "abc" not in task["error"]
    assert task["finished_at"] is not None
    assert task["lease_until"] is None


def test_release_puts_the_task_back_without_counting_the_attempt(db: str) -> None:
    task_id = enqueue(TaskKind.COLLECT, _add_site())
    claim()
    release(task_id, 60)
    task = get_task(task_id)
    assert task["state"] == "queued"
    assert task["attempts"] == 0
    assert task["lease_until"] is None
    assert task["run_after"] > datetime.now(UTC) + timedelta(seconds=30)
    assert claim() is None


def test_expired_tasks_are_requeued_and_then_failed(db: str) -> None:
    task_id = enqueue(TaskKind.COLLECT, _add_site())
    for attempt in (1, 2, 3):
        assert claim()["attempts"] == attempt
        _expire_lease(task_id)
        assert requeue_expired() == 1
        assert get_task(task_id)["state"] == ("queued" if attempt < 3 else "failed")
    task = get_task(task_id)
    assert task["error"] == "lease expired"
    assert task["finished_at"] is not None
    assert task["lease_until"] is None


def test_a_task_within_its_lease_is_left_alone(db: str) -> None:
    task_id = enqueue(TaskKind.COLLECT, _add_site())
    claim()
    assert requeue_expired() == 0
    assert get_task(task_id)["state"] == "running"


def test_claim_passes_over_a_task_another_claimer_has_locked(
    db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    locked = enqueue(TaskKind.COLLECT, _add_site())
    free = enqueue(TaskKind.COLLECT, _add_site("two"))
    # Without SKIP LOCKED the claim would wait for the lock: fail then, do not hang.
    monkeypatch.setenv("PGOPTIONS", "-c lock_timeout=5000")
    with connection() as conn:
        conn.execute("SELECT id FROM tasks WHERE id = %s FOR UPDATE", (locked,))
        assert claim()["id"] == free
        assert claim() is None


def test_two_claimers_at_the_same_moment_get_different_tasks(db: str) -> None:
    sites = [_add_site("one"), _add_site("two")]
    barrier = threading.Barrier(2)

    def claim_together() -> dict | None:
        barrier.wait(timeout=10)
        return claim()

    with ThreadPoolExecutor(max_workers=2) as pool:
        for _ in range(10):
            queued = {enqueue(TaskKind.COLLECT, site) for site in sites}
            futures = [pool.submit(claim_together) for _ in sites]
            claimed = [future.result()["id"] for future in futures]
            assert len(set(claimed)) == 2
            assert set(claimed) == queued
            for task_id in claimed:
                complete(task_id)


def test_many_claimers_never_get_the_same_task(db: str) -> None:
    queued = [enqueue(TaskKind.COLLECT, _add_site(f"site{n}")) for n in range(24)]

    def drain() -> list[int]:
        taken = []
        while (task := claim()) is not None:
            taken.append(task["id"])
        return taken

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(drain) for _ in range(6)]
        claimed = [task_id for future in futures for task_id in future.result()]
    assert sorted(claimed) == queued
