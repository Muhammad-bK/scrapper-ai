"""Three failed runs in a row mark a site, and one good run clears it (ticket T-503, SDD 13.3)."""

from datetime import timedelta

import pytest

from src.collect import collect_site
from src.fetch import RecordedFetcher
from src.models import Outcome, Reason, SiteState
from src.scheduler import schedule_next
from src.sites import create_site, get_site, record_site_result, set_site_state
from tests.fixture_sites import fixture_fetcher
from tests.test_collect import HOST, LIST_URLS, NOW, fixture_pages, make_site, replace_page

FAILED = (Outcome.TOTAL_FAILURE, Reason.STRUCTURE_CHANGED)
GOOD = (Outcome.RESULTS, Reason.NONE)


def new_site() -> int:
    site_id = create_site(f"https://{HOST}/jobs", "Example Orbit Labs", [HOST])
    set_site_state(site_id, SiteState.ACTIVE)
    return site_id


def record(site_id: int, *results: tuple[Outcome, Reason]) -> dict:
    """Record the results in order and return the site row after the last one."""
    for outcome, reason in results:
        row = record_site_result(site_id, 1, outcome, reason, NOW)
    return row


def test_two_failures_leave_the_site_active(db: str) -> None:
    row = record(new_site(), FAILED, FAILED)

    assert (row["consecutive_failures"], row["state"], row["state_reason"]) == (2, "active", None)


def test_third_failure_needs_attention_and_retries_daily(db: str) -> None:
    site_id = new_site()

    row = record(site_id, FAILED, FAILED, (Outcome.TOTAL_FAILURE, Reason.TIMED_OUT))

    assert (row["consecutive_failures"], row["state"]) == (3, "needs_attention")
    assert row["state_reason"] == (
        "Three collections in a row failed (timed_out). The site is retried once a day."
    )
    assert row == get_site(site_id)
    assert schedule_next(site_id, NOW) == NOW + timedelta(hours=24)


@pytest.mark.parametrize("outcome", [Outcome.RESULTS, Outcome.SUCCESSFUL_EMPTY, Outcome.PARTIAL_COVERAGE])
def test_a_good_run_recovers_the_site(db: str, outcome: Outcome) -> None:
    site_id = new_site()
    record(site_id, FAILED, FAILED, FAILED)

    row = record(site_id, (outcome, Reason.NONE))

    assert (row["consecutive_failures"], row["state"], row["state_reason"]) == (0, "active", None)


def test_a_good_run_restarts_the_streak(db: str) -> None:
    row = record(new_site(), FAILED, FAILED, GOOD, FAILED)

    assert (row["consecutive_failures"], row["state"]) == (1, "active")


@pytest.mark.parametrize(
    "neutral",
    [
        (Outcome.SKIPPED, Reason.NONE),
        (Outcome.SKIPPED, Reason.KILL_SWITCH),
        (Outcome.TOTAL_FAILURE, Reason.KILL_SWITCH),
        (Outcome.PARTIAL_COVERAGE, Reason.KILL_SWITCH),
    ],
)
def test_neutral_runs_change_nothing(db: str, neutral: tuple[Outcome, Reason]) -> None:
    site_id = new_site()
    before = record(site_id, FAILED, FAILED)

    assert record(site_id, neutral) == before


def test_authentication_error_counts_as_failed(db: str) -> None:
    failed = (Outcome.AUTHENTICATION_ERROR, Reason.BLOCKED)

    row = record(new_site(), failed, failed, failed)

    assert (row["consecutive_failures"], row["state"]) == (3, "needs_attention")


@pytest.mark.parametrize("state", [SiteState.AWAITING_APPROVAL, SiteState.PAUSED])
def test_other_states_are_kept(db: str, state: SiteState) -> None:
    site_id = new_site()
    set_site_state(site_id, state, "Set by the test.")

    failed = record(site_id, FAILED, FAILED, FAILED)

    assert (failed["consecutive_failures"], failed["state"]) == (3, state)
    assert failed["state_reason"] == "Set by the test."
    good = record(site_id, GOOD)
    assert (good["consecutive_failures"], good["state"]) == (0, state)
    assert good["state_reason"] == "Set by the test."


def test_unknown_site(db: str) -> None:
    with pytest.raises(ValueError, match="site not found"):
        record_site_result(999_999, 1, *FAILED, NOW)


def test_collect_site_marks_and_recovers_the_site(db: str) -> None:
    site_id = make_site()
    pages = fixture_pages("simple_html")
    replace_page(pages, LIST_URLS[0], '<table id="results">', "<table>")

    for number in range(3):
        collect_site(site_id, RecordedFetcher(pages), NOW + timedelta(days=number))

    site = get_site(site_id)
    assert (site["consecutive_failures"], site["state"]) == (3, "needs_attention")
    assert "structure_changed" in site["state_reason"]
    assert site["next_run_at"] == NOW + timedelta(days=2, hours=24)

    collect_site(site_id, fixture_fetcher("simple_html"), NOW + timedelta(days=3))

    site = get_site(site_id)
    assert (site["consecutive_failures"], site["state"], site["state_reason"]) == (0, "active", None)
