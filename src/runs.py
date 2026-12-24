"""How a run ended, and the record kept of every run (SDD 8.2)."""

from pydantic import BaseModel

from src.db import connection
from src.engine import ListResult
from src.logsafe import scrub
from src.models import Completeness, Outcome, Reason, RunKind


class RunDecision(BaseModel):
    outcome: Outcome
    reason: Reason
    complete: bool
    completeness: Completeness | None


class RunCounts(BaseModel):
    seen: int = 0
    site_count: int | None = None
    incomplete: int = 0
    new: int = 0
    changed: int = 0
    closed: int = 0
    pages: int = 0
    requests: int = 0
    bytes: int = 0


def decide_outcome(
    *,
    stopped: bool,
    has_recipe: bool,
    listing: ListResult | None,
    previous_complete_seen: int | None,
    details_left: int,
    has_empty_marker: bool = False,
) -> RunDecision:
    """Apply the outcome table of SDD 8.2: the first matching row wins. No database, no clock."""
    if stopped:
        return _unfinished(Outcome.SKIPPED, Reason.KILL_SWITCH)
    if not has_recipe:
        return _unfinished(Outcome.SKIPPED, Reason.NONE)
    if listing is None:
        raise ValueError("a run with a recipe that was not stopped needs a list result")
    if not listing.jobs:
        return _decide_without_jobs(listing, has_empty_marker)
    return _decide_with_jobs(listing, previous_complete_seen, details_left)


def _unfinished(outcome: Outcome, reason: Reason) -> RunDecision:
    return RunDecision(outcome=outcome, reason=reason, complete=False, completeness=None)


def _decide_without_jobs(listing: ListResult, has_empty_marker: bool) -> RunDecision:
    """Rows 3 to 9."""
    failed = listing.stopped_by == "error"
    if failed and listing.error_status == 401:
        return _unfinished(Outcome.AUTHENTICATION_ERROR, Reason.BLOCKED)
    if not listing.anchors_ok:
        return _unfinished(Outcome.TOTAL_FAILURE, Reason.STRUCTURE_CHANGED)
    if failed:
        return _unfinished(Outcome.TOTAL_FAILURE, listing.error_reason)
    if listing.stopped_by == "limit":
        return _unfinished(Outcome.TOTAL_FAILURE, Reason.LIMIT_REACHED)
    if listing.dropped > 0 or (has_empty_marker and not listing.empty_marker_seen):
        return _unfinished(Outcome.TOTAL_FAILURE, Reason.STRUCTURE_CHANGED)
    return RunDecision(
        outcome=Outcome.SUCCESSFUL_EMPTY,
        reason=Reason.NONE,
        complete=True,
        completeness=_completeness(0, listing.site_count),
    )


def _decide_with_jobs(
    listing: ListResult, previous_complete_seen: int | None, details_left: int
) -> RunDecision:
    """Rows 10 to 14."""
    seen = len(listing.jobs) + listing.dropped
    site_count = listing.site_count
    outcome, reason, complete = Outcome.PARTIAL_COVERAGE, Reason.VALIDATION_FAILED, False
    if listing.stopped_by != "end":
        reason = listing.error_reason or Reason.LIMIT_REACHED
    elif site_count is not None and abs(seen - site_count) > max(2, -(-site_count // 50)):
        pass  # the tolerance is 2% rounded up, in whole numbers
    elif (
        site_count is None
        and previous_complete_seen is not None
        and previous_complete_seen >= 10
        and seen * 2 < previous_complete_seen
    ):
        pass
    elif details_left > 0:
        reason, complete = Reason.LIMIT_REACHED, True
    else:
        outcome, reason, complete = Outcome.RESULTS, Reason.NONE, True
    return RunDecision(
        outcome=outcome,
        reason=reason,
        complete=complete,
        completeness=_completeness(seen, site_count),
    )


def _completeness(seen: int, site_count: int | None) -> Completeness:
    return Completeness.VERIFIED if seen == site_count else Completeness.UNVERIFIED


def start_run(site_id: int, recipe_id: int | None, kind: RunKind) -> int:
    """Insert the run row and return its id."""
    with connection() as conn:
        row = conn.execute(
            "INSERT INTO runs (site_id, recipe_id, kind, started_at) VALUES (%s, %s, %s, now()) RETURNING id",
            (site_id, recipe_id, RunKind(kind)),
        ).fetchone()
    return row["id"]


def finish_run(run_id: int, decision: RunDecision, counts: RunCounts, detail: str | None = None) -> None:
    """Store how the run ended and point the site at it. A run that does not exist raises ValueError."""
    with connection() as conn:
        run = conn.execute(
            """
            UPDATE runs SET
                finished_at = now(), outcome = %(outcome)s, reason = %(reason)s,
                complete = %(complete)s, completeness = %(completeness)s,
                seen_count = %(seen)s, site_count = %(site_count)s, incomplete_count = %(incomplete)s,
                new_count = %(new)s, changed_count = %(changed)s, closed_count = %(closed)s,
                pages = %(pages)s, requests = %(requests)s, bytes = %(bytes)s, detail = %(detail)s
            WHERE id = %(run_id)s
            RETURNING site_id
            """,
            {
                **decision.model_dump(),
                **counts.model_dump(),
                "detail": None if detail is None else scrub(detail),
                "run_id": run_id,
            },
        ).fetchone()
        if run is None:
            raise ValueError("run not found")
        conn.execute(
            """
            UPDATE sites SET last_run_id = %s,
                last_success_at = CASE WHEN %s THEN now() ELSE last_success_at END
            WHERE id = %s
            """,
            (run_id, decision.outcome in (Outcome.RESULTS, Outcome.SUCCESSFUL_EMPTY), run["site_id"]),
        )


def get_run(run_id: int) -> dict | None:
    with connection() as conn:
        return conn.execute("SELECT * FROM runs WHERE id = %s", (run_id,)).fetchone()


def previous_complete_seen(site_id: int) -> int | None:
    """The seen count of the site's latest finished, complete collection run, or None."""
    with connection() as conn:
        row = conn.execute(
            """
            SELECT seen_count FROM runs
            WHERE site_id = %s AND kind = %s AND complete AND finished_at IS NOT NULL
            ORDER BY finished_at DESC, id DESC
            LIMIT 1
            """,
            (site_id, RunKind.COLLECT),
        ).fetchone()
    return None if row is None else row["seen_count"]


def has_complete_run(site_id: int) -> bool:
    return previous_complete_seen(site_id) is not None
