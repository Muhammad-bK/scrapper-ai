"""Freshness numbers (E-03) from the snapshot lines and the daily checks. No network, no database.

    uv run python -m experiments.freshness_report

It prints numbers with sites labelled by letter (A is the first recipe file name in order), ready for
docs/evidence/S0-freshness.md. No site name and no key is printed.

Only complete snapshots say which jobs are there: the anchors were found, the pass reached the end, and it
found a job or the site itself says it has none. A failed read must not look like every job vanishing.
"""

import argparse
import csv
import json
from datetime import datetime
from pathlib import Path
from statistics import median
from string import ascii_uppercase
from typing import Any

DEFAULT_SNAPSHOTS = Path("experiments/output/snapshots.jsonl")
DEFAULT_AUDIT = Path("experiments/output/audit.csv")
INTERVALS = (6, 12, 24)
# A scheduler is never exact: a snapshot this many hours early still counts as the next collection.
_EARLY_HOURS = 1.0

Run = tuple[datetime, set[str]]


def _is_complete(line: dict) -> bool:
    reached_end = line["anchors_ok"] and line["stopped_by"] == "end"
    return reached_end and (bool(line["keys"]) or line["site_count"] == 0)


def _complete_runs(snapshots: list[dict]) -> dict[str, list[Run]]:
    """Per site, the time and keys of every complete snapshot, oldest first. Every site gets an entry."""
    sites: dict[str, list[Run]] = {}
    for line in snapshots:
        runs = sites.setdefault(line["site"], [])
        if _is_complete(line):
            runs.append((datetime.fromisoformat(line["time"]), set(line["keys"])))
    for runs in sites.values():
        runs.sort(key=lambda run: run[0])
    return sites


def _spans(runs: list[Run]) -> dict[str, tuple[int, int]]:
    """For each key, the index of the first and of the last snapshot that shows it."""
    spans: dict[str, tuple[int, int]] = {}
    for index, (_time, keys) in enumerate(runs):
        for key in keys:
            spans[key] = (spans.get(key, (index, index))[0], index)
    return spans


def _whole_lives(runs: list[Run]) -> dict[str, tuple[int, int]]:
    """The keys that both appeared and vanished while we watched. Only their lifetime is known."""
    end = len(runs) - 1
    return {key: (first, last) for key, (first, last) in _spans(runs).items() if first > 0 and last < end}


def _hours(start: datetime, end: datetime) -> float:
    return (end - start).total_seconds() / 3600


def lifetimes(snapshots: list[dict]) -> dict[str, list[float]]:
    """Hours from the first to the last sighting of each job that appeared and vanished, per site."""
    return {
        site: sorted(_hours(runs[first][0], runs[last][0]) for first, last in _whole_lives(runs).values())
        for site, runs in _complete_runs(snapshots).items()
    }


def flicker(snapshots: list[dict]) -> dict[str, int]:
    """Keys missing from exactly one snapshot and present in the ones before and after, per site."""
    counts = {}
    for site, runs in _complete_runs(snapshots).items():
        gone_once: set[str] = set()
        for (_, before), (_, missing), (_, after) in zip(runs, runs[1:], runs[2:], strict=False):
            gone_once |= (before & after) - missing
        counts[site] = len(gone_once)
    return counts


def missed_at_interval(snapshots: list[dict], hours: int) -> dict[str, int]:
    """Jobs that appeared and vanished unseen by a collection every ``hours`` hours, per site.

    The collections are the first snapshot, then each time the first one about ``hours`` after the last.
    """
    counts = {}
    for site, runs in _complete_runs(snapshots).items():
        taken: list[int] = []
        for index, (time, _keys) in enumerate(runs):
            if not taken or _hours(runs[taken[-1]][0], time) >= hours - _EARLY_HOURS:
                taken.append(index)
        seen = set().union(*(runs[index][1] for index in taken))
        counts[site] = sum(
            key not in seen and last < taken[-1] for key, (_first, last) in _whole_lives(runs).items()
        )
    return counts


def count_agreement(snapshots: list[dict]) -> dict[str, float]:
    """Share of snapshots where the number of keys equals the site's own count, per site.

    Incomplete snapshots with a count are included. A site that never showed a count has no entry.
    """
    results: dict[str, list[bool]] = {}
    for line in snapshots:
        if line["site_count"] is not None:
            results.setdefault(line["site"], []).append(len(line["keys"]) == line["site_count"])
    return {site: sum(agreed) / len(agreed) for site, agreed in results.items()}


def changes_per_day(snapshots: list[dict]) -> dict[str, tuple[float, float]]:
    """(new, vanished) jobs per day between the first and last complete snapshot, per site."""
    changes = {}
    for site, runs in _complete_runs(snapshots).items():
        days = _hours(runs[0][0], runs[-1][0]) / 24 if runs else 0
        if days == 0:
            continue
        spans = _spans(runs).values()
        new = sum(first > 0 for first, _last in spans)
        vanished = sum(last < len(runs) - 1 for _first, last in spans)
        changes[site] = (new / days, vanished / days)
    return changes


def audit_numbers(rows: list[dict[str, str]]) -> dict[str, tuple[float | None, float | None]]:
    """(recall, field accuracy) from the daily checks, per site. None where nothing was checked."""
    columns = ("jobs_on_live_page", "jobs_missing", "fields_checked", "fields_right")
    totals: dict[str, list[int]] = {}
    for row in rows:
        total = totals.setdefault(row["site"], [0, 0, 0, 0])
        for index, column in enumerate(columns):
            total[index] += int(row[column])
    return {
        site: (
            (live - missing) / live if live else None,
            right / checked if checked else None,
        )
        for site, (live, missing, checked, right) in totals.items()
    }


def read_snapshots(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _percent(share: float | None) -> str:
    return "n/a" if share is None else f"{share:.1%}"


def report_lines(snapshots: list[dict], audit_rows: list[dict[str, str]]) -> list[str]:
    """The numbers of each site, under a letter."""
    complete = _complete_runs(snapshots)
    lived, flickered, changes = lifetimes(snapshots), flicker(snapshots), changes_per_day(snapshots)
    missed = {hours: missed_at_interval(snapshots, hours) for hours in INTERVALS}
    agreement, audit = count_agreement(snapshots), audit_numbers(audit_rows)
    unknown = sorted(set(audit) - set(complete))
    if unknown:
        raise ValueError(f"{len(unknown)} site name(s) in the daily checks match no snapshot")
    if len(complete) > len(ascii_uppercase):
        raise ValueError("too many sites to label by letter")

    lines = []
    for letter, site in zip(ascii_uppercase, sorted(complete), strict=False):
        total = sum(line["site"] == site for line in snapshots)
        lines.append(f"Site {letter}")
        lines.append(f"  snapshots: {total}, complete: {len(complete[site])}")
        if site in changes:
            lines.append(f"  new per day: {changes[site][0]:.1f}, vanished per day: {changes[site][1]:.1f}")
        if lived[site]:
            lines.append(
                f"  lifetime in hours (jobs seen to appear and vanish: {len(lived[site])}): "
                f"median {median(lived[site]):.1f}, shortest {lived[site][0]:.1f}"
            )
        else:
            lines.append("  lifetime in hours: no job was seen to appear and vanish")
        lines.append(f"  flicker: {flickered[site]}")
        lines.append("  missed: " + ", ".join(f"{missed[h][site]} at {h} h" for h in INTERVALS))
        lines.append(f"  snapshots matching the site's count: {_percent(agreement.get(site))}")
        recall, accuracy = audit.get(site, (None, None))
        lines.append(f"  daily checks: recall {_percent(recall)}, field accuracy {_percent(accuracy)}")
    return lines


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m experiments.freshness_report", description="Print the freshness numbers."
    )
    parser.add_argument("--snapshots", type=Path, default=DEFAULT_SNAPSHOTS)
    parser.add_argument("--audit", type=Path, default=DEFAULT_AUDIT, help="left out if the file is absent")
    args = parser.parse_args(argv)
    rows: list[dict[str, str]] = []
    if args.audit.exists():
        with args.audit.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.DictReader(file))
    print("\n".join(report_lines(read_snapshots(args.snapshots), rows)))


if __name__ == "__main__":
    main()
