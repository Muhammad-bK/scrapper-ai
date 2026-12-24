"""The worker: runs queued tasks from the `tasks` table in a background thread (SDD 11.2).

Start it on its own with `uv run python -m src.worker`, or let the service start it (`src/api.py`).
"""

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import psycopg

from src.collect import collect_site
from src.config import get_settings
from src.db import connection
from src.logsafe import get_logger, scrub
from src.migrate import migrate
from src.models import SiteState, TaskKind
from src.repair import run_repair
from src.retention import apply_retention
from src.sample import sample_recipe
from src.scheduler import run_scheduler
from src.setup_flow import run_assessment, run_setup
from src.sites import get_site
from src.tasks import claim, complete, fail, release, requeue_expired

# The first number of the two-number advisory lock key, so a site lock never meets another lock.
SITE_LOCK_CLASS = 724300
_BUSY_DELAY_SECONDS = 60
_STOP_TIMEOUT_SECONDS = 10.0
_MAX_ERROR_WAIT_SECONDS = 60.0
MIN_WORKERS = 1
MAX_WORKERS = 4

log = get_logger("worker")


def _sample(task: dict) -> dict:
    version = task["payload"]["version"]
    sample = sample_recipe(task["site_id"], version)
    return {"version": version, "jobs": len(sample["jobs"])}


# The site states a queued collection may still run in: the same rule as `scheduler.due_sites`.
_COLLECTED_STATES = (SiteState.ACTIVE, SiteState.NEEDS_ATTENTION)


def _collect(task: dict) -> dict:
    site = get_site(task["site_id"])
    if site is not None and site["state"] not in _COLLECTED_STATES:
        # Queued before the site was paused or retired: its collection has stopped (SDD 13.4).
        return {"skipped": f"the site is {site['state']}"}
    return {"run_id": collect_site(task["site_id"])}


# Task kind -> the function that runs it. Every task with a site, assess, setup and repair too,
# runs while the worker holds that site's lock (work_once).
HANDLERS: dict[str, Callable[[dict], dict]] = {
    TaskKind.SAMPLE: _sample,
    TaskKind.COLLECT: _collect,
}
HANDLERS[TaskKind.ASSESS] = lambda task: run_assessment(task["site_id"])
HANDLERS[TaskKind.SETUP] = lambda task: run_setup(task["payload"]["attempt_id"])
HANDLERS[TaskKind.REPAIR] = lambda task: run_repair(task["payload"]["attempt_id"])
HANDLERS[TaskKind.RETENTION] = lambda task: apply_retention()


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


def _run_caught(task: dict) -> dict | Exception:
    """Run the task and return its result, or the error it raised."""
    try:
        return run_task(task)
    except Exception as error:  # one failing task must not stop the worker; the error is stored and logged
        log.error("task %s (%s) failed: %s", task["id"], task["kind"], scrub(str(error)))
        return error


def _record(task: dict, outcome: dict | Exception) -> None:
    if isinstance(outcome, Exception):
        fail(task["id"], str(outcome))
    else:
        complete(task["id"], outcome)


def work_once() -> bool:
    """Claim one due task and run it. Return False when there was nothing to claim.

    The outcome is stored after the site lock is given back. Until then the task is still `running`,
    so no other claimer takes the site's next task and then finds the lock still held.
    """
    requeue_expired()
    task = claim()
    if task is None:
        return False
    if task["site_id"] is None:
        _record(task, _run_caught(task))
        return True
    with site_lock(task["site_id"]) as taken:
        if not taken:
            release(task["id"], _BUSY_DELAY_SECONDS)
            log.info("task %s put back: site %s is busy", task["id"], task["site_id"])
            return True
        outcome = _run_caught(task)
    _record(task, outcome)
    return True


def run_forever(stop: threading.Event, idle_seconds: float = 1.0, error_seconds: float = 1.0) -> None:
    """Run tasks until the stop event is set, waiting idle_seconds whenever the queue is empty.

    A database error outside a task (requeue, claim, or storing a result) does not end the thread: it is
    logged, and the loop waits error_seconds, twice as long after each error in a row (at most 60
    seconds), then tries again. A task left running by such an error comes back when its lease passes.
    """
    wait = error_seconds
    while not stop.is_set():
        try:
            worked = work_once()
        except psycopg.Error as error:
            log.error("worker loop failed, trying again in %.1f seconds: %s", wait, scrub(str(error)))
            stop.wait(wait)
            wait = min(wait * 2, _MAX_ERROR_WAIT_SECONDS)
            continue
        wait = error_seconds
        if not worked:
            stop.wait(idle_seconds)


def start_in_background() -> tuple[list[threading.Thread], threading.Event]:
    """Start `scraper_workers` worker threads and the scheduler thread, all sharing one stop event.

    Return the started threads and the event that stops them. Raise ValueError when `scraper_workers`
    is not between 1 and 4.
    """
    count = get_settings().scraper_workers
    if not MIN_WORKERS <= count <= MAX_WORKERS:
        raise ValueError(f"SCRAPER_WORKERS must be between {MIN_WORKERS} and {MAX_WORKERS}, not {count}")
    stop = threading.Event()
    threads = [
        threading.Thread(target=run_forever, args=(stop,), name=f"scraper-worker-{number}", daemon=True)
        for number in range(1, count + 1)
    ]
    scheduler = threading.Thread(target=run_scheduler, args=(stop,), name="scraper-scheduler", daemon=True)
    threads.append(scheduler)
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
