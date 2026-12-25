"""The seven success measures of the pilot (SRD "Success measures for release 1"). It only reads.

    uv run python -m experiments.pilot_audit --from 2027-01-04 --to 2027-01-17

The database is the one DATABASE_URL names; it is read in a read-only transaction. No request and no AI call
is made and no file is written. The days are whole UTC days, both ends included.

Copy the sheets of experiments/pilot_templates/ to experiments/input/pilot/ (git-ignored) and fill them
there. Delete the example rows. Sites are named by their id, users by a number of your choosing.

The printed lists show job titles and addresses so that a person can compare them. Never commit a
printout: only the numbers may go into an evidence file.
"""

import argparse
import csv
import random
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

import psycopg
from pydantic import BaseModel

from src.db import connection
from src.delivery import vacancy_matches
from src.models import Criteria, DetailState, Outcome, RunKind, SiteState, VacancyStatus

DEFAULT_AUDITS = Path("experiments/input/pilot")
SAMPLE_SIZE = 10
MAX_GAP_HOURS = 24
AI_PURPOSES = ("setup", "repair")
AI_MONTH_LIMIT_USD = Decimal("10")
UPKEEP_LIMIT_MINUTES = 120

SHEETS = {
    "m1_user_report.csv": ("week_start", "user", "times_opened", "why"),
    "m2_upkeep_log.csv": ("date", "minutes", "what_was_done"),
    "m3_zero_run_audit.csv": ("run_id", "site_really_empty", "note"),
    "m4_site_audit.csv": (
        "date", "site_id", "jobs_on_live_page", "jobs_missing", "fields_checked", "fields_right",
        "jobs_missing_over_24h",
    ),
}

Status = Literal["met", "not met", "needs a person"]
Rows = list[dict[str, str]]


class Measure(BaseModel):
    number: str
    target: str
    status: Status
    lines: list[str] = []


# --- What the database says. ---


def zero_result_runs(conn: psycopg.Connection, start: datetime, end: datetime) -> list[dict]:
    """Every `successful_empty` run started in the period. `empty_marker` is None if the recipe is gone."""
    return conn.execute(
        """
        SELECT runs.id AS run_id, runs.site_id, runs.started_at,
               CASE WHEN recipes.id IS NOT NULL
                    THEN COALESCE(jsonb_typeof(recipes.body #> '{listing,empty_marker}') = 'object', false)
               END AS empty_marker
        FROM runs LEFT JOIN recipes ON recipes.id = runs.recipe_id
        WHERE runs.outcome = %s AND runs.started_at >= %s AND runs.started_at < %s
        ORDER BY runs.started_at, runs.id
        """,
        (Outcome.SUCCESSFUL_EMPTY, start, end),
    ).fetchall()


def pilot_sites(conn: psycopg.Connection, start: datetime, end: datetime) -> list[int]:
    """The sites to audit: those in service now, and those with a collection in the period."""
    rows = conn.execute(
        """
        SELECT id FROM sites WHERE state IN (%s, %s) OR EXISTS (
            SELECT 1 FROM runs WHERE runs.site_id = sites.id AND kind = %s
                AND started_at >= %s AND started_at < %s)
        ORDER BY id
        """,
        (SiteState.ACTIVE, SiteState.NEEDS_ATTENTION, RunKind.COLLECT, start, end),
    ).fetchall()
    return [row["id"] for row in rows]


def sample_for_audit(conn: psycopg.Connection, site_ids: list[int], seed: int) -> dict[int, dict]:
    """Per site: the open vacancy count and up to 10 open vacancies, the same ones for the same seed."""
    samples = {}
    for site_id in site_ids:
        rows = conn.execute(
            "SELECT vacancy_key, title, url FROM vacancies WHERE site_id = %s AND status = %s ORDER BY id",
            (site_id, VacancyStatus.OPEN),
        ).fetchall()
        chosen = random.Random(f"{seed}:{site_id}").sample(rows, min(SAMPLE_SIZE, len(rows)))
        samples[site_id] = {"open": len(rows), "vacancies": chosen}
    return samples


def latest_complete_run_age(
    conn: psycopg.Connection, site_ids: list[int], start: datetime, end: datetime, now: datetime
) -> dict[int, dict]:
    """Per site: hours since the last complete collection, and the longest gap between two in the period.

    The age is taken at `now`, or at the end of the period if that is earlier. None where there is no run.
    """
    until = min(now, end)
    ages = {}
    for site_id in site_ids:
        rows = conn.execute(
            "SELECT finished_at FROM runs WHERE site_id = %s AND kind = %s AND complete"
            " AND finished_at <= %s ORDER BY finished_at",
            (site_id, RunKind.COLLECT, until),
        ).fetchall()
        times = [row["finished_at"] for row in rows]
        inside = [moment for moment in times if moment >= start]
        gaps = [_hours(before, after) for before, after in zip(inside, inside[1:], strict=False)]
        ages[site_id] = {
            "age_hours": _hours(times[-1], until) if times else None,
            "longest_gap_hours": max(gaps, default=None),
        }
    return ages


def delivered_new(conn: psycopg.Connection, start: datetime, end: datetime) -> dict[int, list[dict]]:
    """Per watch id: the full vacancies first seen in the period that match it. No owner id is read."""
    watches = conn.execute("SELECT id, site_id, criteria FROM watches ORDER BY id").fetchall()
    delivered = {}
    for watch in watches:
        criteria = Criteria.model_validate(watch["criteria"])
        rows = conn.execute(
            "SELECT vacancy_key, title, url, description, location, employment_type, work_arrangement"
            " FROM vacancies WHERE site_id = %s AND detail_state = %s"
            " AND first_seen >= %s AND first_seen < %s ORDER BY first_seen, id",
            (watch["site_id"], DetailState.FULL, start, end),
        ).fetchall()
        delivered[watch["id"]] = [row for row in rows if vacancy_matches(criteria, row)]
    return delivered


def ai_calls_by_purpose(conn: psycopg.Connection, start: datetime, end: datetime) -> list[dict]:
    """Calls and cost per month (UTC) and purpose. An unsettled call counts at its reserved amount."""
    rows = conn.execute(
        """
        SELECT to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM') AS month, purpose,
               count(*) AS calls, sum(COALESCE(cost_usd, reserved_usd)) AS cost_usd
        FROM ai_calls WHERE created_at >= %s AND created_at < %s
        GROUP BY 1, 2 ORDER BY 1, 2
        """,
        (start, end),
    ).fetchall()
    return [{**row, "unknown_purpose": row["purpose"] not in AI_PURPOSES} for row in rows]


def _hours(start: datetime, end: datetime) -> float:
    return (end - start).total_seconds() / 3600


# --- One pure function for each measure. ---


def m1_manual_checks(rows: Rows, first: date, last: date) -> Measure:
    kept = [row for row in rows if first - timedelta(days=6) <= _day(row, "week_start") <= last]
    total = sum(_count(row, "times_opened") for row in kept)
    status: Status = "not met" if total else "met" if kept else "needs a person"
    return Measure(
        number=f"{total} manual checks in {len(kept)} report line(s)", target="0", status=status
    )


def m2_upkeep(rows: Rows, first: date, last: date) -> Measure:
    months: dict[str, int] = {}
    for row in rows:
        day = _day(row, "date")
        if first <= day <= last:
            month = day.strftime("%Y-%m")
            months[month] = months.get(month, 0) + _count(row, "minutes")
    worst = max(months.values(), default=0)
    status: Status = "needs a person"
    if months:
        status = "met" if worst <= UPKEEP_LIMIT_MINUTES else "not met"
    return Measure(
        number=f"{worst / 60:.1f} hours in the busiest month",
        target="at most 2 hours a month",
        status=status,
        lines=[f"{month}: {minutes / 60:.1f} hours" for month, minutes in sorted(months.items())],
    )


def m3_false_empty(runs: list[dict], rows: Rows, site_count: int) -> Measure:
    answers: dict[int, set[str]] = {}
    for row in rows:
        answer = (row["site_really_empty"] or "").strip().lower()
        if answer not in ("yes", "no", ""):
            raise ValueError("m3_zero_run_audit.csv: site_really_empty must be yes, no or blank")
        answers.setdefault(_count(row, "run_id"), set()).add(answer)
    false = sum("no" in answers.get(run["run_id"], set()) for run in runs)
    unchecked = sum(not answers.get(run["run_id"], set()) & {"yes", "no"} for run in runs)
    status: Status = "met"
    if false:
        status = "not met"
    elif unchecked or not site_count:  # with no site in the pilot, nothing was shown
        status = "needs a person"
    marker = {True: "yes", False: "no", None: "unknown"}
    return Measure(
        number=f"{false} false of {len(runs)} zero-result run(s), {unchecked} not yet checked",
        target="0",
        status=status,
        lines=[
            f"run {run['run_id']}: site {run['site_id']}, {_utc(run['started_at'])},"
            f" empty marker: {marker[run['empty_marker']]}"
            for run in runs
        ],
    )


def m4_recall_accuracy(rows: Rows, site_ids: list[int], first: date, last: date) -> Measure:
    """Every audited site has to reach both targets, and every pilot site has to be audited."""
    columns = ("jobs_on_live_page", "jobs_missing", "fields_checked", "fields_right")
    totals: dict[int, list[int]] = {}
    for row in _audit_rows(rows, first, last):
        total = totals.setdefault(_count(row, "site_id"), [0, 0, 0, 0])
        for index, column in enumerate(columns):
            total[index] += _count(row, column)

    lines, recalls, accuracies, missed = [], [], [], False
    unchecked = not totals or bool(set(site_ids) - set(totals))
    for site_id, (live, missing, checked, right) in sorted(totals.items()):
        if missing > live or right > checked:
            raise ValueError("m4_site_audit.csv: more jobs missing or fields right than were looked at")
        if live:
            recalls.append((live - missing) / live)
            missed |= (live - missing) * 100 < live * 95
        if checked:
            accuracies.append(right / checked)
            missed |= right * 100 < checked * 98
        unchecked |= not live or not checked
        lines.append(
            f"site {site_id}: recall {_percent((live - missing) / live if live else None)},"
            f" field accuracy {_percent(right / checked if checked else None)}"
        )
    lines += [f"site {site_id}: not audited" for site_id in site_ids if site_id not in totals]
    return Measure(
        number=f"lowest recall {_percent(min(recalls, default=None))},"
        f" lowest field accuracy {_percent(min(accuracies, default=None))}",
        target="recall 95%, field accuracy 98%",
        status="not met" if missed else "needs a person" if unchecked else "met",
        lines=lines,
    )


def m5_time_to_job_engine(ages: dict[int, dict], rows: Rows, first: date, last: date) -> Measure:
    """A long gap does not show that a job was missing, so it asks for a person and does not fail."""
    audited, missing = set(), 0
    for row in _audit_rows(rows, first, last):
        audited.add(_count(row, "site_id"))
        missing += _count(row, "jobs_missing_over_24h")
    lines, doubtful = [], 0
    for site_id, age in sorted(ages.items()):
        hours, gap = age["age_hours"], age["longest_gap_hours"]
        long = hours is None or gap is None or max(hours, gap) > MAX_GAP_HOURS
        doubtful += long
        lines.append(
            f"site {site_id}: last complete run {_hours_text(hours)} ago,"
            f" longest gap {_hours_text(gap)}{' (look)' if long else ''}"
        )
    status: Status = "met"
    if missing:
        status = "not met"
    elif doubtful or not ages or set(ages) - audited:
        status = "needs a person"
    return Measure(
        number=f"{missing} job(s) noted missing over 24 hours, {doubtful} site(s) with a gap to look at",
        target="none missing",
        status=status,
        lines=lines,
    )


def m6_unique_high_yield(delivered: dict[int, list[dict]]) -> Measure:
    """Only Job Engine knows which of these passed triage and came from no other source."""
    lines = []
    for watch_id, jobs in delivered.items():
        lines.append(f"watch {watch_id}: {len(jobs)} new matching job(s)")
        lines += [
            f"  {_shown(job['vacancy_key'])} | {_shown(job['title'])} | {_shown(job['url'])}" for job in jobs
        ]
    return Measure(
        number=f"{sum(map(len, delivered.values()))} new matching job(s) to compare",
        target="at least 5 a month per user",
        status="needs a person",
        lines=lines,
    )


def m7_ai_spending(calls: list[dict]) -> Measure:
    unscheduled = sum(row["calls"] for row in calls if row["unknown_purpose"])
    months: dict[str, Decimal] = {}
    for row in calls:
        months[row["month"]] = months.get(row["month"], Decimal(0)) + row["cost_usd"]
    worst = max(months.values(), default=Decimal(0))
    lines = [
        f"{row['month']} {_shown(row['purpose'])}: {row['calls']} call(s), {row['cost_usd']:.4f} USD"
        + (" FAILURE: unknown purpose" if row["unknown_purpose"] else "")
        for row in calls
    ]
    return Measure(
        number=f"{unscheduled} call(s) on schedule, {worst:.4f} USD in the dearest month",
        target="0 calls on schedule, at most 10 USD a month",
        status="met" if not unscheduled and worst <= AI_MONTH_LIMIT_USD else "not met",
        lines=lines,
    )


# --- The sheets a person fills in. ---


def read_sheet(folder: Path, name: str) -> Rows:
    """The rows of one sheet, or none if the file is not there. A wrong header line stops the run."""
    path = folder / name
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        missing = set(SHEETS[name]) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{name}: missing column(s): {', '.join(sorted(missing))}")
        return list(reader)


def _count(row: dict[str, str], column: str) -> int:
    # The cell is not quoted in the message: a sheet may hold names.
    text = (row[column] or "").strip()
    if not (text.isascii() and text.isdigit()):
        raise ValueError(f"column {column} of a sheet needs a whole number, 0 or more")
    return int(text)


def _day(row: dict[str, str], column: str) -> date:
    try:
        return date.fromisoformat((row[column] or "").strip())
    except ValueError:
        raise ValueError(f"column {column} of a sheet needs a date as YYYY-MM-DD") from None


def _audit_rows(rows: Rows, first: date, last: date) -> Rows:
    return [row for row in rows if first <= _day(row, "date") <= last]


# --- The report. ---


def _percent(share: float | None) -> str:
    return "n/a" if share is None else f"{share:.1%}"


def _hours_text(hours: float | None) -> str:
    return "n/a" if hours is None else f"{hours:.1f} h"


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def _shown(text: str) -> str:
    """Text from a web page on one line, with nothing a terminal would act on."""
    return "".join(char if char.isprintable() else " " for char in text)


def report_lines(
    first: date, last: date, folder: Path, seed: int = 0, now: datetime | None = None
) -> list[str]:
    """One section per measure, then one summary line per measure. It reads and changes nothing."""
    start = datetime.combine(first, time.min, tzinfo=UTC)
    end = datetime.combine(last + timedelta(days=1), time.min, tzinfo=UTC)
    now = now or datetime.now(UTC)
    m1_rows, m2_rows, m3_rows, m4_rows = (read_sheet(folder, name) for name in SHEETS)
    with connection() as conn:
        conn.read_only = True
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        sites = pilot_sites(conn, start, end)
        runs = zero_result_runs(conn, start, end)
        samples = sample_for_audit(conn, sites, seed)
        ages = latest_complete_run_age(conn, sites, start, end, now)
        delivered = delivered_new(conn, start, end)
        calls = ai_calls_by_purpose(conn, start, end)

    measures = {
        "M1 Manual checks by users": m1_manual_checks(m1_rows, first, last),
        "M2 Upkeep": m2_upkeep(m2_rows, first, last),
        "M3 False healthy-but-empty results": m3_false_empty(runs, m3_rows, len(sites)),
        "M4 Recall and field accuracy": m4_recall_accuracy(m4_rows, sites, first, last),
        "M5 Time to Job Engine": m5_time_to_job_engine(ages, m4_rows, first, last),
        "M6 High-yield jobs no other source delivered": m6_unique_high_yield(delivered),
        "M7 AI spending": m7_ai_spending(calls),
    }
    lines = [f"Pilot audit, {first} to {last} (UTC)"]
    for title, measure in measures.items():
        lines += ["", title, *(f"  {line}" for line in measure.lines or ["nothing to list"])]
        if title.startswith("M4"):
            lines.append(f"  To check against the live pages (seed {seed}):")
            for site_id, sample in samples.items():
                lines.append(f"  site {site_id}: {sample['open']} open")
                lines += [
                    f"    {_shown(job['vacancy_key'])} | {_shown(job['title'])} | {_shown(job['url'])}"
                    for job in sample["vacancies"]
                ]
    lines += ["", "Summary"]
    lines += [
        f"{title}: {measure.number}; target: {measure.target}; {measure.status}"
        for title, measure in measures.items()
    ]
    return lines


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m experiments.pilot_audit", description="Print the seven success measures."
    )
    parser.add_argument("--from", dest="first", type=date.fromisoformat, required=True, metavar="YYYY-MM-DD")
    parser.add_argument("--to", dest="last", type=date.fromisoformat, required=True, metavar="YYYY-MM-DD")
    parser.add_argument("--audits", type=Path, default=DEFAULT_AUDITS, help="folder of the filled sheets")
    parser.add_argument("--seed", type=int, default=0, help="another number picks other sample jobs")
    args = parser.parse_args(argv)
    if args.last < args.first:
        parser.error("--to is before --from")
    print("\n".join(report_lines(args.first, args.last, args.audits, args.seed)))


if __name__ == "__main__":
    main()
