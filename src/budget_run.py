"""Run budget: counts what one collection run uses and says when a limit is reached (RCP-6)."""

import time
from collections.abc import Callable

from src.models import Limits


class RunBudget:
    """Counts pages, requests, bytes and seconds for one run."""

    def __init__(self, limits: Limits, clock: Callable[[], float] = time.monotonic):
        self._limits = limits
        self._clock = clock
        self._start = clock()
        self.pages = 0
        self.requests = 0
        self.bytes = 0

    def charge(self, bytes_read: int) -> None:
        """Count one request that was made."""
        self.requests += 1
        self.bytes += bytes_read

    def charge_page(self) -> None:
        """Count one list page that was read."""
        self.pages += 1

    def exhausted(self) -> str | None:
        """Name the first limit that is reached. The page limit is not part of this."""
        if self._clock() - self._start >= self._limits.max_seconds:
            return "max_seconds"
        if self.requests >= self._limits.max_requests:
            return "max_requests"
        if self.bytes >= self._limits.max_megabytes * 1_000_000:
            return "max_megabytes"
        return None

    def pages_left(self) -> bool:
        """May another list page be read?"""
        return self.pages < self._limits.max_pages
