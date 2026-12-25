"""The pilot audit: numbers from a throwaway database and hand-made sheets."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from experiments import pilot_audit as audit
from src.db import connection
from src.models import Criteria
from src.sites import create_site, create_watch

FIRST, LAST = date(2027, 1, 4), date(2027, 1, 17)
START = datetime(2027, 1, 4, tzinfo=UTC)
END = datetime(2027, 1, 18, tzinfo=UTC)
TEMPLATES = Path(audit.__file__).parent / "pilot_templates"


def _sql(query: str, *params: object) -> int | None:
    with connection() as conn:
        cursor = conn.execute(query, params)
        return cursor.fetchone()["id"] if cursor.description else None


def _site(host: str = "careers.example.test") -> int:
    return create_site(f"https://{host}/jobs", "Invented", [host])


def _run(site_id: int, at: datetime, outcome: str = "results", recipe_id: int | None = None) -> int:
    return _sql(
        "INSERT INTO runs (site_id, recipe_id, kind, started_at, finished_at, outcome, complete)"
        " VALUES (%s, %s, 'collect', %s, %s, %s, true) RETURNING id",
        site_id, recipe_id, at, at, outcome,
    )


def _vacancy(
    site_id: int,
    key: str,
    title: str = "Data Engineer",
    first_seen: datetime = START,
    detail_state: str = "full",
    status: str = "open",
) -> None:
    _sql(
        "INSERT INTO vacancies (site_id, vacancy_key, key_strength, url, canonical_url, title, company,"
        " description, detail_state, status, first_seen, last_seen, list_fingerprint, recipe_version,"
        " change_seq) VALUES (%s, %s, 'strong', %s, %s, %s, 'Invented', 'Text', %s, %s, %s, %s, 'f', 1,"
        " nextval('vacancy_change_seq'))",
        site_id, key, f"https://careers.example.test/{key}", f"https://careers.example.test/{key}", title,
        detail_state, status, first_seen, first_seen,
    )


def _call(site_id: int, purpose: str, cost: str | None, at: datetime = START) -> None:
    attempt = _sql(
        "INSERT INTO ai_attempts (site_id, kind, max_cost_usd, requested_by)"
        " VALUES (%s, 'setup', 1, 'u1') RETURNING id",
        site_id,
    )
    _sql(
        "INSERT INTO ai_calls (attempt_id, site_id, purpose, provider, model, reserved_usd, cost_usd,"
        " created_at) VALUES (%s, %s, %s, 'fake', 'fake', 0.5, %s, %s)",
        attempt, site_id, purpose, cost, at,
    )


def _audit_row(site_id: int, missing: int = 0, **changed: str) -> dict[str, str]:
    row = {
        "date": "2027-01-05", "site_id": str(site_id), "jobs_on_live_page": "100",
        "jobs_missing": str(missing), "fields_checked": "100", "fields_right": "100",
        "jobs_missing_over_24h": "0",
    }
    return {**row, **changed}


def test_zero_result_runs_of_the_period(db: str) -> None:
    site = _site()
    with_marker = _sql(
        "INSERT INTO recipes (site_id, version, origin, body) VALUES (%s, 1, 'hand', %s) RETURNING id",
        site, '{"listing": {"empty_marker": {"css": "p.none"}}}',
    )
    without = _sql(
        "INSERT INTO recipes (site_id, version, origin, body) VALUES (%s, 2, 'hand', %s) RETURNING id",
        site, '{"listing": {"empty_marker": null}}',
    )
    one = _run(site, START, "successful_empty", with_marker)
    two = _run(site, END - timedelta(minutes=1), "successful_empty", without)
    _run(site, END, "successful_empty", with_marker)
    _run(site, START)
    with connection() as conn:
        runs = audit.zero_result_runs(conn, START, END)
    assert [(run["run_id"], run["empty_marker"]) for run in runs] == [(one, True), (two, False)]


def test_sample_is_open_limited_and_repeatable(db: str) -> None:
    site = _site()
    for number in range(15):
        _vacancy(site, f"k{number}")
    _vacancy(site, "gone", status="closed")
    with connection() as conn:
        first = audit.sample_for_audit(conn, [site], seed=7)[site]
        again = audit.sample_for_audit(conn, [site], seed=7)[site]
    assert first == again
    assert first["open"] == 15
    keys = [job["vacancy_key"] for job in first["vacancies"]]
    assert len(set(keys)) == 10 and "gone" not in keys


def test_a_30_hour_gap_is_found(db: str) -> None:
    site = _site()
    for hours in (0, 6, 36, 42):
        _run(site, START + timedelta(hours=hours))
    with connection() as conn:
        ages = audit.latest_complete_run_age(conn, [site], START, END, START + timedelta(hours=45))
    assert ages[site] == {"age_hours": 3.0, "longest_gap_hours": 30.0}
    measure = audit.m5_time_to_job_engine(ages, [_audit_row(site)], FIRST, LAST)
    assert measure.status == "needs a person"


def test_m5_from_the_daily_audit() -> None:
    ages = {1: {"age_hours": 3.0, "longest_gap_hours": 6.0}}
    assert audit.m5_time_to_job_engine(ages, [_audit_row(1)], FIRST, LAST).status == "met"
    noted = [_audit_row(1, jobs_missing_over_24h="1")]
    assert audit.m5_time_to_job_engine(ages, noted, FIRST, LAST).status == "not met"
    assert audit.m5_time_to_job_engine(ages, [], FIRST, LAST).status == "needs a person"


def test_delivered_new_counts_matching_full_new_vacancies(db: str) -> None:
    site = _site()
    watch = create_watch(site, "owner-secret-1", Criteria(role_keywords=["data"]))
    _vacancy(site, "counted")
    _vacancy(site, "other-role", title="Chef")
    _vacancy(site, "before", first_seen=START - timedelta(seconds=1))
    _vacancy(site, "after", first_seen=END)
    _vacancy(site, "listed", detail_state="listed_only")
    with connection() as conn:
        delivered = audit.delivered_new(conn, START, END)
    assert [job["vacancy_key"] for job in delivered[watch]] == ["counted"]
    text = "\n".join(audit.report_lines(FIRST, LAST, TEMPLATES, now=END))
    assert "owner-secret-1" not in text


def test_ai_calls_add_up_per_month_and_flag_an_unknown_purpose(db: str) -> None:
    site = _site()
    _call(site, "setup", "0.2")
    _call(site, "setup", None)  # not settled: the reserved 0.5 counts
    with connection() as conn:
        calls = audit.ai_calls_by_purpose(conn, START, END)
    assert [(row["month"], row["calls"], float(row["cost_usd"])) for row in calls] == [("2027-01", 2, 0.7)]
    assert audit.m7_ai_spending(calls).status == "met"

    _call(site, "collect", "0.1")
    with connection() as conn:
        measure = audit.m7_ai_spending(audit.ai_calls_by_purpose(conn, START, END))
    assert measure.status == "not met"
    assert measure.number.startswith("1 call(s) on schedule")


def test_m2_adds_up_the_minutes_of_a_month() -> None:
    rows = [{"date": "2027-01-05", "minutes": "50"}, {"date": "2027-01-09", "minutes": "40"}]
    measure = audit.m2_upkeep(rows, FIRST, LAST)
    assert (measure.number, measure.status) == ("1.5 hours in the busiest month", "met")


@pytest.mark.parametrize(("missing", "status"), [(3, "met"), (10, "not met")])
def test_m4_recall(missing: int, status: str) -> None:
    measure = audit.m4_recall_accuracy([_audit_row(1, missing)], [1], FIRST, LAST)
    assert measure.status == status
    assert f"recall {100 - missing:.1f}%" in measure.number


def test_m4_a_site_with_no_audit_needs_a_person() -> None:
    assert audit.m4_recall_accuracy([_audit_row(1)], [1, 2], FIRST, LAST).status == "needs a person"


@pytest.mark.parametrize(("answer", "status"), [("yes", "met"), ("no", "not met"), ("", "needs a person")])
def test_m3_from_the_audit(answer: str, status: str) -> None:
    runs = [{"run_id": 4, "site_id": 1, "started_at": START, "empty_marker": True}]
    rows = [{"run_id": "4", "site_really_empty": answer}]
    assert audit.m3_false_empty(runs, rows, 1).status == status


def test_m1_any_manual_check_fails() -> None:
    row = {"week_start": "2027-01-04", "times_opened": "0"}
    assert audit.m1_manual_checks([row], FIRST, LAST).status == "met"
    assert audit.m1_manual_checks([row, {**row, "times_opened": "2"}], FIRST, LAST).status == "not met"


def test_the_templates_have_their_columns_and_an_example_that_does_not_count() -> None:
    for name, columns in audit.SHEETS.items():
        lines = (TEMPLATES / name).read_text(encoding="utf-8").splitlines()
        assert len(lines) == 2 and lines[0] == ",".join(columns)
    assert audit.m2_upkeep(audit.read_sheet(TEMPLATES, "m2_upkeep_log.csv"), FIRST, LAST).status == (
        "needs a person"
    )


def test_an_empty_database_prints_a_report(
    db: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    audit.main(["--from", "2027-01-04", "--to", "2027-01-17", "--audits", str(tmp_path)])
    summary = capsys.readouterr().out.split("Summary\n")[1].splitlines()
    assert [line.split()[0] for line in summary] == [f"M{number}" for number in range(1, 8)]
    statuses = [line.rsplit("; ", 1)[1] for line in summary]
    assert statuses == ["needs a person"] * 6 + ["met"]
    assert list(tmp_path.iterdir()) == []
