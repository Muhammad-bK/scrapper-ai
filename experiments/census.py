"""Site census (E-02): look once at each careers site on the owner's list and count what can be read.

One assessment per site, through the normal fetcher and all its rules. No AI call, and no page content is
written to disk. The list, the CSV and the database are the owner's own: only numbers may be committed.

    uv run python -m experiments.census

The defaults are --input experiments/input/sites.txt and --out experiments/output/census.csv.
"""

import argparse
import csv
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from psycopg.conninfo import conninfo_to_dict

from src.assess import assess_site
from src.config import get_settings
from src.identity import normalize_site_url
from src.sites import create_site, find_site_by_url

DEFAULT_INPUT = Path("experiments/input/sites.txt")
DEFAULT_OUT = Path("experiments/output/census.csv")

COLUMNS = [
    "host",
    "reachable",
    "allowed",
    "platform",
    "structured_data",
    "job_links",
    "needs_login",
    "needs_browser",
    "redirect_host",
    "supported",
    "reason",
]
_BOOL_COLUMNS = ("reachable", "allowed", "structured_data", "needs_login", "needs_browser", "supported")
# The stored reason for a redirect names a host, and the summary must not.
REDIRECT_LABEL = "The page redirects to another host."


def name_is_experiment(name: str) -> bool:
    """Experiment rows stay out of the working database: only a name ending in ``_exp`` is used."""
    return name.endswith("_exp")


def _check_settings() -> None:
    """Stop before anything is stored or requested when the run is not set up.

    Without a contact every fetch is refused, and each site would be stored as not supported.
    """
    settings = get_settings()
    name = conninfo_to_dict(settings.database_url).get("dbname") or ""
    if not name_is_experiment(str(name)):
        raise SystemExit("DATABASE_URL must name a database whose name ends in _exp. Nothing was done.")
    contact = (settings.scraper_contact or "").strip()
    if not contact or not contact.isascii() or not contact.isprintable():
        raise SystemExit("SCRAPER_CONTACT is not set, or is not plain ASCII. Nothing was done.")


def read_urls(path: Path) -> list[str]:
    """The normalised URLs of the list, each once. A line that is not a web address is named and left out."""
    urls: dict[str, None] = {}  # keeps the order
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            url = normalize_site_url(line)
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise ValueError("not a web address")
        except ValueError:
            print(f"Line {number} is not a web address (it needs http:// or https://). Left out.")
            continue
        urls[url] = None
    return list(urls)


def census_row(url: str) -> dict[str, Any]:
    """Assess one site and return its row. A site assessed before is read from the database instead."""
    host = urlsplit(url).hostname
    site = find_site_by_url(url)
    if site is None:
        site_id = create_site(url, host, [])
    else:
        site_id = site["id"]
    if site is not None and site["assessment"] is not None:
        assessment = site["assessment"]
    else:  # new, or stored by a run that stopped before it was assessed
        assessment = assess_site(site_id)[0].model_dump()
    return {"host": host, **{column: assessment[column] for column in COLUMNS[1:]}}


def run_census(input_path: Path, out_path: Path) -> list[dict[str, Any]]:
    """Assess every site on the list and write one CSV row for each, as soon as it is known."""
    _check_settings()
    urls = read_urls(input_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    with out_path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=COLUMNS)
        writer.writeheader()
        for url in urls:
            row = census_row(url)
            rows.append(row)
            writer.writerow({name: _cell(value) for name, value in row.items()})
            file.flush()
    return rows


def _cell(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else value


def read_rows(path: Path) -> list[dict[str, Any]]:
    """The rows of a census CSV, with their types back."""
    with path.open(encoding="utf-8", newline="") as file:
        rows: list[dict[str, Any]] = list(csv.DictReader(file))
    for row in rows:
        for column in _BOOL_COLUMNS:
            row[column] = row[column] == "true"
        row["job_links"] = int(row["job_links"])
        for column in ("platform", "redirect_host", "reason"):
            row[column] = row[column] or None
    return rows


def summarise(rows: list[dict[str, Any]]) -> dict:
    """The numbers of the census. It holds no host name, so it may go into an evidence file.

    A site counts as custom-built when its page was read and no platform was found. A site whose page was
    not read is neither custom-built nor, unless its address shows one, on a platform.
    """
    unsupported = Counter(
        REDIRECT_LABEL if row["redirect_host"] else row["reason"] for row in rows if not row["supported"]
    )
    return {
        "total": len(rows),
        "supported": sum(row["supported"] for row in rows),
        "unsupported": dict(unsupported),
        "structured_data": sum(row["structured_data"] for row in rows),
        "platforms": dict(Counter(row["platform"] for row in rows if row["platform"])),
        "custom_built": sum(row["reachable"] and not row["platform"] for row in rows),
    }


def _print_summary(summary: dict) -> None:
    print(f"Sites in total: {summary['total']}")
    print(f"Supported: {summary['supported']}")
    print(f"Unsupported: {sum(summary['unsupported'].values())}")
    for reason, count in sorted(summary["unsupported"].items()):
        print(f"  {count}  {reason}")
    print(f"With structured job data: {summary['structured_data']}")
    print("Per platform:")
    for platform, count in sorted(summary["platforms"].items()):
        print(f"  {count}  {platform}")
    print(f"Custom-built (page read, no platform found): {summary['custom_built']}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m experiments.census", description="Run the site census.")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="one URL per line")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="the CSV to write or read")
    parser.add_argument(
        "--summary-only", action="store_true", help="print the summary of an existing CSV, make no request"
    )
    args = parser.parse_args(argv)
    rows = read_rows(args.out) if args.summary_only else run_census(args.input, args.out)
    _print_summary(summarise(rows))


if __name__ == "__main__":
    main()
