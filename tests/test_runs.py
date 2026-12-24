"""Run records and outcome (ticket T-204)."""

import pytest

from src.engine import ListedJob, ListResult
from src.models import Completeness, Outcome, Reason, RunKind
from src.runs import (
    RunCounts,
    RunDecision,
    decide_outcome,
    finish_run,
    get_run,
    has_complete_run,
    previous_complete_seen,
    start_run,
)
from src.sites import create_site, get_site

HOST = "careers.example.test"


def _listing(jobs: int = 0, **facts: object) -> ListResult:
    base = {
        "pages": 1,
        "site_count": None,
        "anchors_ok": True,
        "empty_marker_seen": False,
        "stopped_by": "end",
    }
    listed = [ListedJob(fields={}, page_url=f"https://{HOST}/jobs") for _ in range(jobs)]
    return ListResult(jobs=listed, **{**base, **facts})


def _decide(listing: ListResult | None, **given: object) -> RunDecision:
    arguments = {"stopped": False, "has_recipe": True, "previous_complete_seen": None, "details_left": 0}
    return decide_outcome(listing=listing, **{**arguments, **given})


def _shape(decision: RunDecision) -> tuple[Outcome, Reason, bool, Completeness | None]:
    return decision.outcome, decision.reason, decision.complete, decision.completeness


def _failed(reason: Reason) -> tuple[Outcome, Reason, bool, None]:
    return Outcome.TOTAL_FAILURE, reason, False, None


# --- One test per row of the table ---


def test_row_1_stopped() -> None:
    decision = _decide(None, stopped=True)
    assert _shape(decision) == (Outcome.SKIPPED, Reason.KILL_SWITCH, False, None)


def test_row_2_no_recipe() -> None:
    decision = _decide(None, has_recipe=False)
    assert _shape(decision) == (Outcome.SKIPPED, Reason.NONE, False, None)


def test_row_3_authentication_error() -> None:
    listing = _listing(stopped_by="error", error_status=401, error_reason=Reason.BLOCKED)
    assert _shape(_decide(listing)) == (Outcome.AUTHENTICATION_ERROR, Reason.BLOCKED, False, None)


def test_row_4_anchor_missing() -> None:
    listing = _listing(anchors_ok=False, stopped_by="error", error_reason=Reason.SITE_ERROR)
    assert _shape(_decide(listing)) == _failed(Reason.STRUCTURE_CHANGED)


def test_row_5_first_page_failed() -> None:
    listing = _listing(stopped_by="error", error_status=503, error_reason=Reason.SITE_ERROR)
    assert _shape(_decide(listing)) == _failed(Reason.SITE_ERROR)


def test_row_6_limit_before_any_job() -> None:
    assert _shape(_decide(_listing(stopped_by="limit"))) == _failed(Reason.LIMIT_REACHED)


def test_row_7_only_dropped_items() -> None:
    assert _shape(_decide(_listing(dropped=3))) == _failed(Reason.STRUCTURE_CHANGED)


def test_row_8_empty_marker_not_on_the_page() -> None:
    decision = _decide(_listing(), has_empty_marker=True)
    assert _shape(decision) == _failed(Reason.STRUCTURE_CHANGED)


@pytest.mark.parametrize(("has_marker", "marker_seen"), [(False, False), (True, True)])
def test_row_9_successful_empty(has_marker: bool, marker_seen: bool) -> None:
    decision = _decide(_listing(empty_marker_seen=marker_seen), has_empty_marker=has_marker)
    assert _shape(decision) == (Outcome.SUCCESSFUL_EMPTY, Reason.NONE, True, Completeness.UNVERIFIED)


def test_row_9_with_a_count_of_zero_is_verified() -> None:
    assert _decide(_listing(site_count=0)).completeness == Completeness.VERIFIED


@pytest.mark.parametrize(
    ("stopped_by", "error_reason", "expected"),
    [("error", Reason.TIMED_OUT, Reason.TIMED_OUT), ("limit", None, Reason.LIMIT_REACHED)],
)
def test_row_10_list_pass_stopped(stopped_by: str, error_reason: Reason | None, expected: Reason) -> None:
    decision = _decide(_listing(1, stopped_by=stopped_by, error_reason=error_reason))
    assert _shape(decision) == (Outcome.PARTIAL_COVERAGE, expected, False, Completeness.UNVERIFIED)


def test_row_11_count_disagrees() -> None:
    decision = _decide(_listing(1, site_count=4))
    assert _shape(decision) == (
        Outcome.PARTIAL_COVERAGE, Reason.VALIDATION_FAILED, False, Completeness.UNVERIFIED,
    )


def test_row_12_far_fewer_than_last_time() -> None:
    decision = _decide(_listing(4), previous_complete_seen=10)
    assert _shape(decision) == (
        Outcome.PARTIAL_COVERAGE, Reason.VALIDATION_FAILED, False, Completeness.UNVERIFIED,
    )


def test_row_13_details_left() -> None:
    decision = _decide(_listing(1), details_left=1)
    assert _shape(decision) == (
        Outcome.PARTIAL_COVERAGE, Reason.LIMIT_REACHED, True, Completeness.UNVERIFIED,
    )


def test_row_14_results() -> None:
    assert _shape(_decide(_listing(1))) == (Outcome.RESULTS, Reason.NONE, True, Completeness.UNVERIFIED)


# --- Edges ---


@pytest.mark.parametrize(
    ("seen", "site_count", "outcome", "completeness"),
    [
        (100, 100, Outcome.RESULTS, Completeness.VERIFIED),
        (99, 100, Outcome.RESULTS, Completeness.UNVERIFIED),
        (97, 100, Outcome.PARTIAL_COVERAGE, Completeness.UNVERIFIED),
        (4, 5, Outcome.RESULTS, Completeness.UNVERIFIED),
        (147, 150, Outcome.RESULTS, Completeness.UNVERIFIED),  # 2% of 150 is 3
        (146, 150, Outcome.PARTIAL_COVERAGE, Completeness.UNVERIFIED),
        (148, 151, Outcome.RESULTS, Completeness.UNVERIFIED),  # 2% of 151 rounds up to 4
        (103, 100, Outcome.PARTIAL_COVERAGE, Completeness.UNVERIFIED),  # too many counts too
    ],
)
def test_the_sites_count(seen: int, site_count: int, outcome: Outcome, completeness: Completeness) -> None:
    decision = _decide(_listing(seen, site_count=site_count))
    assert (decision.outcome, decision.completeness) == (outcome, completeness)


def test_dropped_items_count_as_seen() -> None:
    decision = _decide(_listing(7, dropped=3, site_count=10))
    assert (decision.outcome, decision.completeness) == (Outcome.RESULTS, Completeness.VERIFIED)


@pytest.mark.parametrize(
    ("seen", "previous", "outcome"),
    [
        (4, 12, Outcome.PARTIAL_COVERAGE),
        (4, 9, Outcome.RESULTS),
        (6, 12, Outcome.RESULTS),  # exactly half is enough
    ],
)
def test_compared_with_the_last_complete_run(seen: int, previous: int, outcome: Outcome) -> None:
    assert _decide(_listing(seen), previous_complete_seen=previous).outcome == outcome


def test_the_last_run_is_ignored_when_the_site_gives_a_count() -> None:
    decision = _decide(_listing(4, site_count=4), previous_complete_seen=100)
    assert decision.outcome == Outcome.RESULTS


def test_a_stopped_site_with_no_recipe_gives_row_1() -> None:
    assert _decide(None, stopped=True, has_recipe=False).reason == Reason.KILL_SWITCH


def test_a_recipe_run_without_a_list_result_is_refused() -> None:
    with pytest.raises(ValueError):
        _decide(None)


# --- Records ---

RESULTS = RunDecision(
    outcome=Outcome.RESULTS, reason=Reason.NONE, complete=True, completeness=Completeness.VERIFIED
)
FAILURE = RunDecision(
    outcome=Outcome.TOTAL_FAILURE, reason=Reason.TIMED_OUT, complete=False, completeness=None
)


@pytest.fixture
def site_id(db: str) -> int:
    return create_site(f"https://{HOST}/jobs", "Example", [HOST])


def _run(
    site_id: int, decision: RunDecision, seen: int = 0, kind: RunKind = RunKind.COLLECT
) -> int:
    run_id = start_run(site_id, None, kind)
    finish_run(run_id, decision, RunCounts(seen=seen))
    return run_id


def test_a_started_run_has_no_outcome(site_id: int) -> None:
    row = get_run(start_run(site_id, None, RunKind.COLLECT))
    assert row["outcome"] is None
    assert row["finished_at"] is None
    assert row["started_at"] is not None
    assert (row["site_id"], row["recipe_id"], row["kind"]) == (site_id, None, "collect")


def test_finish_run_stores_the_decision_and_every_count(site_id: int) -> None:
    run_id = start_run(site_id, None, RunKind.COLLECT)
    counts = RunCounts(
        seen=11, site_count=12, incomplete=1, new=2, changed=3, closed=4, pages=5, requests=6, bytes=2**40
    )
    finish_run(run_id, RESULTS, counts)

    row = get_run(run_id)
    expected = {
        "outcome": "results", "reason": "none", "complete": True, "completeness": "verified",
        "seen_count": 11, "site_count": 12, "incomplete_count": 1, "new_count": 2,
        "changed_count": 3, "closed_count": 4, "pages": 5, "requests": 6, "bytes": 2**40, "detail": None,
    }
    assert {name: row[name] for name in expected} == expected
    assert row["finished_at"] is not None
    assert get_site(site_id)["last_run_id"] == run_id


def test_detail_is_scrubbed(site_id: int) -> None:
    run_id = start_run(site_id, None, RunKind.COLLECT)
    finish_run(run_id, FAILURE, RunCounts(), f"failed at https://{HOST}/jobs?token=abc")
    detail = get_run(run_id)["detail"]
    assert detail.startswith("failed at")
    assert "abc" not in detail


@pytest.mark.parametrize("outcome", [Outcome.RESULTS, Outcome.SUCCESSFUL_EMPTY])
def test_a_healthy_run_sets_last_success(site_id: int, outcome: Outcome) -> None:
    assert get_site(site_id)["last_success_at"] is None
    _run(site_id, RESULTS.model_copy(update={"outcome": outcome}))
    assert get_site(site_id)["last_success_at"] is not None


def test_a_failed_run_keeps_last_success(site_id: int) -> None:
    _run(site_id, RESULTS)
    before = get_site(site_id)["last_success_at"]
    failed_id = _run(site_id, FAILURE)
    site = get_site(site_id)
    assert site["last_success_at"] == before
    assert site["last_run_id"] == failed_id


def test_finishing_a_missing_run_is_refused(db: str) -> None:
    with pytest.raises(ValueError):
        finish_run(999, RESULTS, RunCounts())


def test_previous_complete_seen_takes_the_latest_complete_collect_run(site_id: int) -> None:
    assert previous_complete_seen(site_id) is None
    assert not has_complete_run(site_id)
    _run(site_id, RESULTS, seen=20)
    _run(site_id, RESULTS, seen=15)
    assert previous_complete_seen(site_id) == 15
    assert has_complete_run(site_id)


def test_previous_complete_seen_ignores_other_runs(site_id: int) -> None:
    _run(site_id, RESULTS, seen=50, kind=RunKind.SAMPLE)
    _run(site_id, FAILURE, seen=60)
    start_run(site_id, None, RunKind.COLLECT)  # never finished
    assert previous_complete_seen(site_id) is None
    assert not has_complete_run(site_id)

    _run(site_id, RESULTS, seen=20)
    _run(site_id, RESULTS, seen=30, kind=RunKind.SAMPLE)
    _run(site_id, FAILURE, seen=40)
    assert previous_complete_seen(site_id) == 20
