"""Pulling vacancies for a watch (ticket T-208, SDD 9.3 and 10.2)."""

from datetime import UTC, datetime

import pytest

from src.db import connection
from src.delivery import PullResult, coverage, pull, vacancy_matches
from src.identity import list_fingerprint
from src.models import Completeness, Criteria, KeyStrength, Outcome, Reason, RunKind
from src.runs import RunCounts, RunDecision, finish_run, start_run
from src.sites import create_site, create_watch
from src.vacancies import CHANGE_SEQ_LOCK, SeenJob, apply_run_results

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
LONG = "A long and honest description of an invented job at an invented company. " * 4
SHORT = "Too short."

# The keys of the vacancy example in SDD 10.2.
SDD_KEYS = {
    "site_id", "vacancy_key", "key_strength", "event", "status", "title", "url", "canonical_url",
    "company", "location", "description", "posting_id", "posted_at", "source_updated_at", "closes_at",
    "employment_type", "work_arrangement", "department", "pay", "language", "first_seen", "last_seen",
    "present_at_setup", "changed_fields", "recipe_version",
}  # fmt: skip

TITLES = {
    1: "Working Student Software Development",
    2: "Invented Data Engineer",
    3: "Working Student Marketing",
    4: "Invented Accountant",
    5: "Invented Gardener",  # incomplete: its description is too short
}


def _job(number: int, *, description: str = LONG, detail_fetched: bool = True) -> SeenJob:
    list_fields = {
        "title": TITLES.get(number, f"Invented role {number}"),
        "url": f"https://careers.example.test/jobs/{number}",
    }
    fields = dict(list_fields)
    if detail_fetched:
        fields["description"] = description
    return SeenJob(
        key=f"id:{number}",
        key_strength=KeyStrength.STRONG,
        fields=fields,
        list_fingerprint=list_fingerprint(list_fields),
        detail_fetched=detail_fetched,
        detail_ok=True,
    )


def _apply(site_id: int, seen: list[SeenJob]) -> None:
    apply_run_results(
        site_id=site_id,
        recipe_version=2,
        company_default="Example Ltd",
        seen=seen,
        dropped=0,
        before_first_complete_run=False,
        now=NOW,
    )


@pytest.fixture
def site(db: str) -> int:
    """A site with five vacancies: four full, one incomplete."""
    site_id = create_site("https://careers.example.test/jobs", "Example Ltd", ["careers.example.test"])
    _apply(site_id, [_job(1), _job(2), _job(3), _job(4), _job(5, description=SHORT)])
    return site_id


def _watch(site_id: int, owner_id: str = "owner-a", **criteria: object) -> int:
    return create_watch(site_id, owner_id, Criteria(**criteria))


def _seqs(site_id: int) -> dict[str, int]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT vacancy_key, change_seq FROM vacancies WHERE site_id = %s", (site_id,)
        ).fetchall()
    return {row["vacancy_key"]: row["change_seq"] for row in rows}


def _pull(watch_id: int, cursor: int = 0, owner_id: str = "owner-a", **kwargs: int) -> PullResult:
    result = pull(watch_id, owner_id, cursor, **kwargs)
    assert result is not None
    counts = result.coverage
    assert counts.matched + counts.held_back == counts.collected  # DEL-4, in every test
    return result


def _keys(result: PullResult) -> list[str]:
    return [vacancy["vacancy_key"] for vacancy in result.vacancies]


# --- Cursor ---


def test_empty_criteria_returns_every_full_vacancy_in_order(site: int) -> None:
    result = _pull(_watch(site))
    seqs = _seqs(site)
    assert _keys(result) == ["id:1", "id:2", "id:3", "id:4"]
    assert [seqs[key] for key in _keys(result)] == sorted(seqs[key] for key in _keys(result))
    assert result.has_more is False
    assert result.cursor == max(seqs.values())
    assert result.coverage.model_dump() == {"collected": 4, "matched": 4, "held_back": 0, "incomplete": 1}


def test_pulling_with_the_returned_cursor_returns_nothing_new(site: int) -> None:
    watch_id = _watch(site)
    first = _pull(watch_id)
    again = _pull(watch_id, first.cursor)
    assert again.vacancies == []
    assert again.cursor == first.cursor
    assert again.has_more is False


def test_a_repeated_pull_is_safe(site: int) -> None:
    watch_id = _watch(site)
    first = _pull(watch_id)
    _pull(watch_id, first.cursor)
    repeat = _pull(watch_id, 0)
    assert repeat.vacancies == first.vacancies
    assert repeat.cursor == first.cursor


def test_pull_changes_no_row(site: int) -> None:
    with connection() as conn:
        before = conn.execute("SELECT * FROM vacancies ORDER BY id").fetchall()
    _pull(_watch(site))
    with connection() as conn:
        assert conn.execute("SELECT * FROM vacancies ORDER BY id").fetchall() == before


def test_limit_pages_through_the_rows(site: int) -> None:
    watch_id = _watch(site)
    seqs = sorted(_seqs(site).values())
    first = _pull(watch_id, limit=2)
    assert _keys(first) == ["id:1", "id:2"]
    assert first.has_more is True
    assert first.cursor == seqs[1]
    rest = _pull(watch_id, first.cursor, limit=2)
    assert _keys(rest) == ["id:3", "id:4"]  # id:5 is read but not kept
    assert rest.has_more is True
    assert rest.cursor == seqs[3]
    last = _pull(watch_id, rest.cursor, limit=2)
    assert last.vacancies == []
    assert last.has_more is False
    assert last.cursor == seqs[4]


def test_cursor_moves_past_rows_that_were_read_but_not_kept(site: int) -> None:
    result = _pull(_watch(site, role_keywords=["astronaut"]))
    assert result.vacancies == []
    assert result.cursor == max(_seqs(site).values())
    assert result.coverage.model_dump() == {"collected": 4, "matched": 0, "held_back": 4, "incomplete": 1}


def test_cursor_on_an_empty_site_stays_put(db: str) -> None:
    site_id = create_site("https://careers.example.test/jobs", "Example Ltd", ["careers.example.test"])
    result = _pull(_watch(site_id), 17)
    assert result.vacancies == []
    assert result.cursor == 17
    assert result.has_more is False


def test_a_writer_that_has_not_committed_is_not_skipped(site: int) -> None:
    """A row whose `change_seq` is taken but not yet committed must still arrive later (no gaps)."""
    watch_id = _watch(site)
    first = _pull(watch_id)
    with connection() as writer:
        writer.execute("SELECT pg_advisory_xact_lock(%s)", (CHANGE_SEQ_LOCK,))
        writer.execute(
            "UPDATE vacancies SET title = 'Invented Gardener Lead', description = %s, detail_state = 'full', "
            "change_seq = nextval('vacancy_change_seq') WHERE site_id = %s AND vacancy_key = 'id:5'",
            (LONG, site),
        )
        during = _pull(watch_id, first.cursor)
        assert during.vacancies == []
        assert during.cursor == first.cursor
    after = _pull(watch_id, during.cursor)
    assert _keys(after) == ["id:5"]


# --- Filter and coverage ---


def test_role_keywords_filter_and_coverage(site: int) -> None:
    result = _pull(_watch(site, role_keywords=["working student"]))
    assert _keys(result) == ["id:1", "id:3"]
    assert result.coverage.model_dump() == {"collected": 4, "matched": 2, "held_back": 2, "incomplete": 1}
    assert result.cursor == max(_seqs(site).values())


def test_coverage_on_its_own(site: int) -> None:
    assert coverage(site, Criteria(role_keywords=["working student"])).model_dump() == {
        "collected": 4,
        "matched": 2,
        "held_back": 2,
        "incomplete": 1,
    }
    assert coverage(site, Criteria()).model_dump() == {
        "collected": 4,
        "matched": 4,
        "held_back": 0,
        "incomplete": 1,
    }


def test_vacancy_matches_uses_the_loose_filter() -> None:
    row = {
        "title": "Invented Engineer",
        "description": "Join as a working student.",
        "location": None,
        "employment_type": "PART_TIME",
        "work_arrangement": None,
    }
    assert vacancy_matches(Criteria(role_keywords=["working student"]), row)
    assert vacancy_matches(Criteria(employment_types=["part-time"]), row)
    assert not vacancy_matches(Criteria(excluded_title_keywords=["engineer"]), row)
    assert not vacancy_matches(Criteria(role_keywords=["astronaut"]), row)


def test_listed_only_is_never_returned_and_counts_as_held_back(site: int) -> None:
    _apply(site, [_job(6, detail_fetched=False)])
    with connection() as conn:
        state = conn.execute("SELECT detail_state FROM vacancies WHERE vacancy_key = 'id:6'").fetchone()
    assert state["detail_state"] == "listed_only"
    result = _pull(_watch(site))
    assert "id:6" not in _keys(result)
    assert result.cursor == max(_seqs(site).values())
    assert result.coverage.model_dump() == {"collected": 5, "matched": 4, "held_back": 1, "incomplete": 1}


def test_a_row_with_removed_text_is_never_kept(site: int) -> None:
    with connection() as conn:
        conn.execute(
            "UPDATE vacancies SET text_removed_at = %s, change_seq = nextval('vacancy_change_seq') "
            "WHERE site_id = %s AND vacancy_key = 'id:2'",
            (NOW, site),
        )
    result = _pull(_watch(site))
    assert "id:2" not in _keys(result)
    assert result.coverage.model_dump() == {"collected": 4, "matched": 3, "held_back": 1, "incomplete": 1}


def test_a_closed_vacancy_arrives_with_event_closed(site: int) -> None:
    watch_id = _watch(site)
    first = _pull(watch_id)
    with connection() as conn:
        conn.execute(
            "UPDATE vacancies SET status = 'closed', closed_at = %s, "
            "change_seq = nextval('vacancy_change_seq') WHERE site_id = %s AND vacancy_key = 'id:3'",
            (NOW, site),
        )
    result = _pull(watch_id, first.cursor)
    assert _keys(result) == ["id:3"]
    assert result.vacancies[0]["event"] == "closed"
    assert result.vacancies[0]["status"] == "closed"
    # Coverage is over open vacancies only.
    assert result.coverage.model_dump() == {"collected": 3, "matched": 3, "held_back": 0, "incomplete": 1}


# --- Owner isolation ---


def test_another_owner_gets_none(site: int) -> None:
    watch_id = _watch(site)
    assert pull(watch_id, "owner-b", 0) is None
    assert pull(watch_id + 1000, "owner-a", 0) is None  # not there: the same answer


def test_each_owner_sees_only_its_own_watch(site: int) -> None:
    watch_a = _watch(site, "owner-a", role_keywords=["working student"])
    watch_b = _watch(site, "owner-b", role_keywords=["accountant"])
    assert _keys(_pull(watch_a, owner_id="owner-a")) == ["id:1", "id:3"]
    assert _keys(_pull(watch_b, owner_id="owner-b")) == ["id:4"]
    assert pull(watch_b, "owner-a", 0) is None
    assert pull(watch_a, "owner-b", 0) is None


def test_bad_cursor_or_limit_is_refused(site: int) -> None:
    watch_id = _watch(site)
    with pytest.raises(ValueError):
        pull(watch_id, "owner-a", -1)
    with pytest.raises(ValueError):
        pull(watch_id, "owner-a", 0, limit=0)


# --- Shape ---


def test_vacancy_dict_has_exactly_the_sdd_keys(site: int) -> None:
    result = _pull(_watch(site))
    vacancy = result.vacancies[0]
    assert set(vacancy) == SDD_KEYS
    assert vacancy["site_id"] == site
    assert vacancy["event"] == "new"
    assert vacancy["status"] == "open"
    assert vacancy["key_strength"] == "strong"
    assert vacancy["company"] == "Example Ltd"
    assert vacancy["first_seen"] == "2026-12-01T09:00:00Z"
    assert vacancy["last_seen"] == "2026-12-01T09:00:00Z"
    assert vacancy["changed_fields"] == []
    assert vacancy["recipe_version"] == 2
    assert vacancy["present_at_setup"] is False
    assert "change_seq" not in vacancy
    assert "text_removed_at" not in vacancy


def test_last_run_is_none_then_the_latest_collect_run(site: int) -> None:
    watch_id = _watch(site)
    assert _pull(watch_id).last_run is None

    sample = start_run(site, None, RunKind.SAMPLE)
    decision = RunDecision(
        outcome=Outcome.RESULTS, reason=Reason.NONE, complete=True, completeness=Completeness.VERIFIED
    )
    finish_run(sample, decision, RunCounts(seen=5, site_count=5))
    assert _pull(watch_id).last_run is None  # a sample run is not a collect run

    older = start_run(site, None, RunKind.COLLECT)
    finish_run(older, decision, RunCounts(seen=5, site_count=5))
    newer = start_run(site, None, RunKind.COLLECT)
    finish_run(newer, decision, RunCounts(seen=5, site_count=6))
    start_run(site, None, RunKind.COLLECT)  # still running: not finished

    last_run = _pull(watch_id).last_run
    assert last_run is not None
    assert set(last_run) == {
        "run_id", "finished_at", "outcome", "reason", "completeness", "seen_count", "site_count",
    }  # fmt: skip
    assert last_run["run_id"] == newer
    assert last_run["outcome"] == "results"
    assert last_run["reason"] == "none"
    assert last_run["completeness"] == "verified"
    assert last_run["seen_count"] == 5
    assert last_run["site_count"] == 6
    assert last_run["finished_at"].endswith("Z")
    datetime.strptime(last_run["finished_at"], "%Y-%m-%dT%H:%M:%SZ")
