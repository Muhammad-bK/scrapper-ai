"""What ``LiveFetcher`` keeps beyond one request (SDD 6.2, 6.5, 13.5). Nothing here opens a connection.

- The database-backed defaults: the robots.txt cache, the daily request counter and the stop switches.
- The start time of the last request to each site, shared by every fetcher in this process, so the
  two-second spacing holds across threads and not only inside one fetcher. Across processes, the worker's
  advisory lock on the site (SDD 11.2) keeps one site in one collection at a time.
"""

import threading
from collections.abc import Callable

from src.db import connection
from src.robots import load_cached, save_cached
from src.sites import is_stopped


class DatabaseRobotsCache:
    """The default robots.txt cache: the ``robots_cache`` table, rows kept for 24 hours (SDD 6.5)."""

    def load(self, host: str) -> dict | None:
        return load_cached(host)

    def save(self, host: str, status: int, body: str) -> None:
        save_cached(host, status, body)


class DatabaseFetchCounter:
    """The default daily counter: the ``fetch_counters`` row for ``(site_id, current_date)``."""

    def __init__(self, site_id: int):
        self.site_id = site_id

    def count_today(self) -> int:
        with connection() as conn:
            row = conn.execute(
                "SELECT requests FROM fetch_counters WHERE site_id = %s AND day = current_date",
                (self.site_id,),
            ).fetchone()
        return 0 if row is None else row["requests"]

    def add_one(self) -> None:
        with connection() as conn:
            conn.execute(
                """
                INSERT INTO fetch_counters (site_id, day, requests) VALUES (%s, current_date, 1)
                ON CONFLICT (site_id, day) DO UPDATE SET requests = fetch_counters.requests + 1
                """,
                (self.site_id,),
            )


def database_stop_check(site_id: int) -> Callable[[], bool]:
    """The default stop check: true when ``sites.stopped`` or ``service_state.stop_all`` is on."""

    def stopped() -> bool:
        return is_stopped(site_id)

    return stopped


class PaceSlot:
    """One site's spacing. Hold ``lock`` from the wait until the request has started."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.last_start: float | None = None  # on the clock the slot was made for


_slots_lock = threading.Lock()
# Keyed by the clock too: times from two different clocks cannot be compared. Every real fetcher uses
# ``time.monotonic``, so in the service there is exactly one slot per site.
_slots: dict[tuple[int, Callable[[], float]], PaceSlot] = {}


def pace_slot(site_id: int, clock: Callable[[], float]) -> PaceSlot:
    with _slots_lock:
        return _slots.setdefault((site_id, clock), PaceSlot())
