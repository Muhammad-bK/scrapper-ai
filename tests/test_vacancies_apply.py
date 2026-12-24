"""Applying run results to vacancies (ticket T-206, SDD 8.6)."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

import src.vacancies as vacancies
from src.db import connection
from src.identity import list_fingerprint
from src.models import DetailState, KeyStrength
from src.runs import RunCounts
from src.sites import create_site
from src.vacancies import SeenJob, apply_run_results, known_vacancies

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
LONG = "A long and honest description of an invented job. " * 6  # 300 characters
SHORT = "x" * 50


def _site(host: str = "careers.example.test") -> int:
    return create_site(f"https://{host}/jobs", "Example Ltd", [host])


def _job(
    number: int,
    *,
    description: str | None = LONG,
    detail_fetched: bool = True,
    detail_ok: bool = True,
    **extra: str,
) -> SeenJob:
    list_fields = {"title": f"Invented role {number}", "url": f"https://careers.example.test/jobs/{number}"}
    fields = {**list_fields, **extra}
    if description is not None and detail_fetched and detail_ok:
        fields["description"] = description
    return SeenJob(
        key=f"id:{number}",
        key_strength=KeyStrength.STRONG,
        fields=fields,
        list_fingerprint=list_fingerprint(list_fields),
        detail_fetched=detail_fetched,
        detail_ok=detail_ok,
    )


def _apply(
    site_id: int,
    seen: list[SeenJob],
    *,
    now: datetime = NOW,
    dropped: int = 0,
    before_first_complete_run: bool = False,
) -> RunCounts:
    return apply_run_results(
        site_id=site_id,
        recipe_version=1,
        company_default="Example Ltd",
        seen=seen,
        dropped=dropped,
        before_first_complete_run=before_first_complete_run,
        now=now,
    )


def _rows(site_id: int) -> dict[str, dict]:
    with connection() as conn:
        rows = conn.execute("SELECT * FROM vacancies WHERE site_id = %s", (site_id,)).fetchall()
    return {row["vacancy_key"]: row for row in rows}


# --- New jobs and repeats ---


def test_three_new_full_jobs(db: str) -> None:
    site_id = _site()
    counts = _apply(site_id, [_job(1), _job(2), _job(3)])
    rows = _rows(site_id)
    assert len(rows) == 3
    for row in rows.values():
        assert row["status"] == "open"
        assert row["detail_state"] == "full"
        assert row["last_event"] == "new"
        assert row["first_seen"] == row["last_seen"] == NOW
        assert row["detail_fetched_at"] == NOW
        assert row["recipe_version"] == 1
        assert row["key_strength"] == "strong"
        assert row["canonical_url"] == row["url"]
    seqs = [rows[f"id:{n}"]["change_seq"] for n in (1, 2, 3)]
    assert seqs == sorted(seqs) and len(set(seqs)) == 3
    assert counts == RunCounts(seen=3, new=3, incomplete=0)


def test_same_jobs_again_are_not_new(db: str) -> None:
    site_id = _site()
    _apply(site_id, [_job(1), _job(2), _job(3)])
    before = _rows(site_id)
    later = NOW + timedelta(hours=1)
    counts = _apply(site_id, [_job(1), _job(2), _job(3)], now=later)
    after = _rows(site_id)
    assert counts.new == 0 and counts.seen == 3
    for key, row in after.items():
        assert row["last_seen"] == later
        assert row["first_seen"] == NOW
        assert row["change_seq"] == before[key]["change_seq"]
        assert row["last_event"] == "new"


def test_applying_the_same_results_twice_changes_nothing(db: str) -> None:
    site_id = _site()
    seen = [_job(1), _job(2, description=SHORT), _job(3, detail_fetched=False)]
    _apply(site_id, seen)
    before = _rows(site_id)
    counts = _apply(site_id, seen)
    assert _rows(site_id) == before
    assert counts.new == 0


def test_known_vacancy_resets_missed_runs(db: str) -> None:
    site_id = _site()
    _apply(site_id, [_job(1)])
    with connection() as conn:
        conn.execute("UPDATE vacancies SET missed_runs = 1 WHERE site_id = %s", (site_id,))
    _apply(site_id, [_job(1)], now=NOW + timedelta(hours=1))
    assert _rows(site_id)["id:1"]["missed_runs"] == 0


# --- Detail states ---


def test_short_description_is_incomplete(db: str) -> None:
    site_id = _site()
    counts = _apply(site_id, [_job(1, description=SHORT)])
    row = _rows(site_id)["id:1"]
    assert row["detail_state"] == "incomplete"
    assert row["description"] == SHORT
    assert counts.incomplete == 1 and counts.new == 1


def test_failed_detail_read_is_incomplete(db: str) -> None:
    site_id = _site()
    counts = _apply(site_id, [_job(1, detail_ok=False)])
    row = _rows(site_id)["id:1"]
    assert row["detail_state"] == "incomplete"
    assert row["description"] is None
    assert row["detail_fetched_at"] == NOW
    assert counts.incomplete == 1


def test_new_job_without_detail_is_listed_only(db: str) -> None:
    site_id = _site()
    counts = _apply(site_id, [_job(1, detail_fetched=False)])
    row = _rows(site_id)["id:1"]
    assert row["detail_state"] == "listed_only"
    assert row["description"] is None
    assert row["detail_fetched_at"] is None
    assert counts.incomplete == 0 and counts.new == 1


def test_listed_only_job_that_becomes_full_is_new_again(db: str) -> None:
    site_id = _site()
    _apply(site_id, [_job(1, detail_fetched=False)])
    first = _rows(site_id)["id:1"]
    later = NOW + timedelta(hours=1)
    counts = _apply(site_id, [_job(1)], now=later)
    row = _rows(site_id)["id:1"]
    assert row["detail_state"] == "full"
    assert row["last_event"] == "new"
    assert row["change_seq"] > first["change_seq"]
    assert row["description"] == LONG
    assert row["detail_fetched_at"] == later
    assert row["first_seen"] == NOW
    assert counts.new == 1


def test_incomplete_job_that_becomes_full_is_new_again(db: str) -> None:
    site_id = _site()
    _apply(site_id, [_job(1, description=SHORT)])
    first = _rows(site_id)["id:1"]
    _apply(site_id, [_job(1)], now=NOW + timedelta(hours=1))
    row = _rows(site_id)["id:1"]
    assert row["detail_state"] == "full"
    assert row["change_seq"] > first["change_seq"]


def test_full_job_seen_without_detail_keeps_description_and_state(db: str) -> None:
    site_id = _site()
    _apply(site_id, [_job(1, pay="Invented pay")])
    first = _rows(site_id)["id:1"]
    counts = _apply(site_id, [_job(1, detail_fetched=False)], now=NOW + timedelta(hours=1))
    row = _rows(site_id)["id:1"]
    assert row["detail_state"] == "full"
    assert row["description"] == LONG
    assert row["pay"] == "Invented pay"
    assert row["detail_fetched_at"] == NOW
    assert row["change_seq"] == first["change_seq"]
    assert counts.new == 0


def test_full_job_with_a_failed_read_stays_full_and_is_not_new_again(db: str) -> None:
    site_id = _site()
    _apply(site_id, [_job(1)])
    first = _rows(site_id)["id:1"]
    failed = _apply(site_id, [_job(1, detail_ok=False)], now=NOW + timedelta(hours=1))
    again = _apply(site_id, [_job(1)], now=NOW + timedelta(hours=2))
    row = _rows(site_id)["id:1"]
    assert row["detail_state"] == "full"
    assert row["description"] == LONG
    assert row["change_seq"] == first["change_seq"]
    assert failed.new == again.new == 0
    assert failed.incomplete == 0


def test_list_fields_are_refreshed_without_detail(db: str) -> None:
    site_id = _site()
    _apply(site_id, [_job(1)])
    moved = _job(1, detail_fetched=False)
    moved.fields["title"] = "Invented role 1, renamed"
    moved.list_fingerprint = list_fingerprint(moved.fields)
    _apply(site_id, [moved], now=NOW + timedelta(hours=1))
    row = _rows(site_id)["id:1"]
    assert row["title"] == "Invented role 1, renamed"
    assert row["list_fingerprint"] == moved.list_fingerprint
    assert row["description"] == LONG


def test_successful_detail_read_refreshes_every_field(db: str) -> None:
    site_id = _site()
    _apply(site_id, [_job(1, pay="Invented pay", location="Invented town")])
    later = NOW + timedelta(hours=1)
    _apply(site_id, [_job(1, description=LONG + " More.", location="Other town")], now=later)
    row = _rows(site_id)["id:1"]
    assert row["description"] == LONG + " More."
    assert row["location"] == "Other town"
    assert row["pay"] is None
    assert row["detail_fetched_at"] == later


# --- Set-up, columns and counts ---


@pytest.mark.parametrize("before", [True, False])
def test_present_at_setup(db: str, before: bool) -> None:
    site_id = _site()
    _apply(site_id, [_job(1)], before_first_complete_run=before)
    assert _rows(site_id)["id:1"]["present_at_setup"] is before


def test_present_at_setup_is_not_changed_for_known_rows(db: str) -> None:
    site_id = _site()
    _apply(site_id, [_job(1)], before_first_complete_run=True)
    _apply(site_id, [_job(1), _job(2)], before_first_complete_run=False)
    rows = _rows(site_id)
    assert rows["id:1"]["present_at_setup"] is True
    assert rows["id:2"]["present_at_setup"] is False


def test_company_default_and_own_company(db: str) -> None:
    site_id = _site()
    _apply(site_id, [_job(1), _job(2, company="Invented Subsidiary")])
    rows = _rows(site_id)
    assert rows["id:1"]["company"] == "Example Ltd"
    assert rows["id:2"]["company"] == "Invented Subsidiary"


def test_updated_at_goes_to_source_updated_at(db: str) -> None:
    site_id = _site()
    _apply(site_id, [_job(1, updated_at="2026-11-30")])
    assert _rows(site_id)["id:1"]["source_updated_at"] == "2026-11-30"


def test_all_field_columns_are_stored(db: str) -> None:
    site_id = _site()
    extra = {
        "location": "Invented town",
        "posting_id": "1",
        "posted_at": "2026-11-01",
        "closes_at": "2026-12-31",
        "employment_type": "full time",
        "work_arrangement": "hybrid",
        "department": "Invented department",
        "pay": "Invented pay",
        "language": "en",
    }
    job = _job(1, **extra)
    job.fields["url"] = "https://Careers.Example.test/jobs/1/?utm_source=x#top"
    _apply(site_id, [job])
    row = _rows(site_id)["id:1"]
    for column, value in extra.items():
        assert row[column] == value
    assert row["canonical_url"] == "https://careers.example.test/jobs/1"


def test_dropped_items_count_as_seen_and_incomplete(db: str) -> None:
    site_id = _site()
    counts = _apply(site_id, [_job(1), _job(2, description=SHORT)], dropped=2)
    assert counts == RunCounts(seen=4, new=2, incomplete=3)


def test_known_vacancies_has_one_entry_per_key(db: str) -> None:
    site_id = _site()
    _apply(site_id, [_job(1), _job(2, detail_fetched=False), _job(3, description=SHORT)])
    known = known_vacancies(site_id)
    assert set(known) == {"id:1", "id:2", "id:3"}
    assert set(known["id:1"]) == {
        "id",
        "status",
        "detail_state",
        "list_fingerprint",
        "detail_fetched_at",
        "title",
        "location",
        "employment_type",
        "pay",
        "closes_at",
        "text_removed_at",
    }
    assert known["id:2"]["detail_state"] == DetailState.LISTED_ONLY
    assert known["id:3"]["detail_state"] == DetailState.INCOMPLETE
    assert known_vacancies(_site("other.example.test")) == {}


def test_two_sites_leave_each_other_alone(db: str) -> None:
    first, second = _site("a.example.test"), _site("b.example.test")
    _apply(first, [_job(1), _job(2)])
    counts = _apply(second, [_job(1, detail_fetched=False)], now=NOW + timedelta(hours=1))
    assert counts.new == 1
    rows_first, rows_second = _rows(first), _rows(second)
    assert set(rows_first) == {"id:1", "id:2"}
    assert all(row["last_seen"] == NOW and row["detail_state"] == "full" for row in rows_first.values())
    assert rows_second["id:1"]["detail_state"] == "listed_only"
    assert rows_second["id:1"]["change_seq"] > rows_first["id:2"]["change_seq"]


# --- One transaction ---


def test_lock_is_the_first_statement_of_one_transaction(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    site_id = _site()
    statements: list[tuple[int, str]] = []
    real = vacancies.connection

    @contextmanager
    def recording() -> Iterator[psycopg.Connection]:
        with real() as conn:
            original = conn.execute

            def execute(query: str, *args: object, **kwargs: object) -> psycopg.Cursor:
                statements.append((id(conn), " ".join(query.split())))
                return original(query, *args, **kwargs)

            monkeypatch.setattr(conn, "execute", execute)
            yield conn

    monkeypatch.setattr(vacancies, "connection", recording)
    _apply(site_id, [_job(1), _job(2)])
    assert statements[0][1] == "SELECT pg_advisory_xact_lock(%s)"
    assert len({conn_id for conn_id, _ in statements}) == 1
    assert vacancies.CHANGE_SEQ_LOCK == 724100


def test_an_error_part_way_writes_nothing(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    site_id = _site()
    real = vacancies.canonical_url
    calls = []

    def failing(url: str) -> str:
        calls.append(url)
        if len(calls) == 2:
            raise RuntimeError("invented failure")
        return real(url)

    monkeypatch.setattr(vacancies, "canonical_url", failing)
    with pytest.raises(RuntimeError):
        _apply(site_id, [_job(1), _job(2)])
    assert _rows(site_id) == {}


def test_duplicate_keys_are_refused(db: str) -> None:
    site_id = _site()
    with pytest.raises(ValueError):
        _apply(site_id, [_job(1), _job(1)])
    assert _rows(site_id) == {}


def test_job_without_url_is_refused(db: str) -> None:
    site_id = _site()
    job = _job(1)
    del job.fields["url"]
    with pytest.raises(ValueError):
        _apply(site_id, [job])
