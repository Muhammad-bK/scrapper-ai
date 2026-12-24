"""The worker: runs queued tasks from the `tasks` table in a background thread (SDD 11.2).

Start it on its own with `uv run python -m src.worker`, or let the service start it (`src/api.py`).
"""

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from src.collect import collect_site
from src.db import connection
from src.logsafe import get_logger, scrub
from src.migrate import migrate
from src.models import TaskKind
from src.sample import sample_recipe
from src.scheduler import run_scheduler
from src.tasks import claim, complete, fail, release, requeue_expired

# The first number of the two-number advisory lock key, so a site lock never meets another lock.
SITE_LOCK_CLASS = 724300
_BUSY_DELAY_SECONDS = 60
_STOP_TIMEOUT_SECONDS = 10.0

log = get_logger("worker")


def _sample(task: dict) -> dict:
    version = task["payload"]["version"]
    sample = sample_recipe(task["site_id"], version)
    return {"version": version, "jobs": len(sample["jobs"])}


def _collect(task: dict) -> dict:
    return {"run_id": collect_site(task["site_id"])}


# Task kind -> the function that runs it. Later tickets add assess, setup, repair and retention.
HANDLERS: dict[str, Callable[[dict], dict]] = {
    TaskKind.SAMPLE: _sample,
    TaskKind.COLLECT: _collect,
}


def run_task(task: dict) -> dict:
    """Run one claimed task with its handler and return the handler's small result."""
    handler = HANDLERS.get(task["kind"])
    if handler is None:
        raise ValueError(f"unknown task kind: {task['kind']}")
    return handler(task)


@contextmanager
def site_lock(site_id: int) -> Iterator[bool]:
    """Try to take the site's advisory lock and yield whether it was taken.

    The lock belongs to its own connection, which stays open until the block ends. It keeps two
    claimers, threads or processes, from running two tasks for one site at once, and so keeps the
    two-second spacing between requests to a site across processes too.
    """
    with connection() as conn:
        conn.autocommit = True  # no transaction stays open while the task runs
        taken = conn.execute(
            "SELECT pg_try_advisory_lock(%s, %s) AS taken", (SITE_LOCK_CLASS, site_id)
        ).fetchone()["taken"]
        try:
            yield taken
        finally:
            if taken:
                conn.execute("SELECT pg_advisory_unlock(%s, %s)", (SITE_LOCK_CLASS, site_id))


def _run_and_record(task: dict) -> None:
    try:
        result = run_task(task)
    except Exception as error:  # one failing task must not stop the worker; the error is stored and logged
        log.error("task %s (%s) failed: %s", task["id"], task["kind"], scrub(str(error)))
        fail(task["id"], str(error))
        return
    complete(task["id"], result)


def work_once() -> bool:
    """Claim one due task and run it. Return False when there was nothing to claim."""
    requeue_expired()
    task = claim()
    if task is None:
        return False
    if task["site_id"] is None:
        _run_and_record(task)
        return True
    with site_lock(task["site_id"]) as taken:
        if not taken:
            release(task["id"], _BUSY_DELAY_SECONDS)
            log.info("task %s put back: site %s is busy", task["id"], task["site_id"])
            return True
        _run_and_record(task)
    return True


def run_forever(stop: threading.Event, idle_seconds: float = 1.0) -> None:
    """Run tasks until the stop event is set, waiting idle_seconds whenever the queue is empty."""
    while not stop.is_set():
        if not work_once():
            stop.wait(idle_seconds)


def start_in_background() -> tuple[list[threading.Thread], threading.Event]:
    """Start the worker and scheduler threads. Return the started threads and the event that stops them."""
    stop = threading.Event()
    threads = [
        threading.Thread(target=run_forever, args=(stop,), name="scraper-worker-1", daemon=True),
        threading.Thread(target=run_scheduler, args=(stop,), name="scraper-scheduler", daemon=True),
    ]
    for thread in threads:
        thread.start()
    return threads, stop


def stop_background(
    threads: list[threading.Thread], stop: threading.Event, timeout_seconds: float = _STOP_TIMEOUT_SECONDS
) -> None:
    """Set the stop event and wait for the threads, at most timeout_seconds for all of them together."""
    stop.set()
    deadline = time.monotonic() + timeout_seconds
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))
    still_running = [thread.name for thread in threads if thread.is_alive()]
    if still_running:
        log.warning("threads still running after %s seconds: %s", timeout_seconds, ", ".join(still_running))


def main() -> None:
    """Migrate the database, then run tasks until Ctrl-C."""
    migrate()
    log.info("worker started; press Ctrl-C to stop")
    try:
        run_forever(threading.Event())
    except KeyboardInterrupt:
        log.info("worker stopped")


if __name__ == "__main__":
    main()
