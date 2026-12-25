"""How much memory one collection over a large site needs (REL-4, ticket T-608).

    uv run python -m experiments.memory_check [--jobs 2000]

It builds a site of invented jobs in memory, runs one collection over it with a recorded fetcher, so no
request goes to any website and no AI is called, and prints the process's highest memory use. It works
in a throwaway database on the server of TEST_DATABASE_URL and drops it afterwards. Exit 1 when the
peak is above the limit, or when the run did not read the site.
"""

import argparse
import os
import random
import resource
import secrets
import sys
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

import src.api  # noqa: F401  (load what the running service loads, so it is part of the measurement)
from src.collect import collect_site
from src.config import get_settings, reset_settings_cache
from src.fetch import RecordedFetcher
from src.migrate import migrate
from src.models import Criteria, Recipe, RecipeOrigin
from src.recipes import decide_recipe, save_recipe
from src.runs import get_run
from src.sites import create_site, create_watch

LIMIT_MB = 400  # 1 MB = 1,000,000 bytes
HOST = "careers.example.test"
OWNER = "memory-check"
PAGE_SIZE = 200
DESCRIPTION_WORDS = 600  # about 4,000 characters for each job
# A run may make at most 2,000 requests, list pages included, so the last few jobs are not opened.
LIMITS = {"max_pages": 200, "max_requests": 2000, "max_megabytes": 500, "max_seconds": 3600}
_WORDS = "team build plan review ship learn support design test measure write share improve own".split()

RECIPE = {
    "schema_version": 1,
    "start_urls": [f"https://{HOST}/jobs"],
    "listing": {
        "format": "html",
        "item": {"css": "tr.job-row"},
        "fields": [
            {"name": "title", "css": "a.job-link"},
            {"name": "url", "css": "a.job-link", "attr": "href"},
            {"name": "location", "css": "td.location"},
        ],
        "pagination": {"kind": "param", "param": "page", "start": 1, "step": 1},
        "anchors": [{"css": "table#results"}],
    },
    "detail": {"format": "html", "fields": [{"name": "description", "main_text": True}]},
    "limits": LIMITS,
}


def _list_page(numbers: range) -> str:
    rows = "".join(
        f'<tr class="job-row"><td><a class="job-link" href="/job/{n}">Invented Role {n}</a></td>'
        f'<td class="location">Sampletown</td></tr>'
        for n in numbers
    )
    return f'<html><body><table id="results"><tbody>{rows}</tbody></table></body></html>'


def _job_page(number: int) -> str:
    words = random.Random(number).choices(_WORDS, k=DESCRIPTION_WORDS)
    paragraphs = "".join(f"<p>{' '.join(words[i : i + 60])}.</p>" for i in range(0, len(words), 60))
    return (
        f"<html><head><title>Invented Role {number}</title></head><body><nav>Home Jobs About</nav>"
        f"<main><article><h1>Invented Role {number}</h1>{paragraphs}</article></main>"
        f"<footer>Invented company</footer></body></html>"
    )


def build_pages(jobs: int) -> dict[str, tuple[str, str]]:
    """The whole site as the recorded fetcher takes it: url -> (content type, body)."""
    pages: dict[str, tuple[str, str]] = {}
    page_count = (jobs + PAGE_SIZE - 1) // PAGE_SIZE
    # One page past the end is empty, which is how paging by number stops.
    for page in range(1, page_count + 2):
        first = (page - 1) * PAGE_SIZE + 1
        numbers = range(first, min(first + PAGE_SIZE, jobs + 1))
        pages[f"https://{HOST}/jobs?page={page}"] = ("text/html", _list_page(numbers))
    for number in range(1, jobs + 1):
        pages[f"https://{HOST}/job/{number}"] = ("text/html", _job_page(number))
    return pages


@contextmanager
def throwaway_database() -> Iterator[None]:
    """A new, migrated database that DATABASE_URL points at inside the block. It is dropped afterwards."""
    server = get_settings().test_database_url
    name = f"job_scraper_test_{secrets.token_hex(6)}"
    previous = os.environ.get("DATABASE_URL")
    with psycopg.connect(server, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        os.environ["DATABASE_URL"] = make_conninfo(server, dbname=name)
        reset_settings_cache()
        migrate()
        yield
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
        reset_settings_cache()
        with psycopg.connect(server, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


def run_collection(jobs: int) -> dict:
    """Collect the invented site once and return the stored run."""
    pages = build_pages(jobs)
    with throwaway_database():
        recipe = Recipe.model_validate(RECIPE)
        site_id = create_site(recipe.start_urls[0], "Invented company", [HOST])
        row = save_recipe(site_id, recipe, RecipeOrigin.HAND)
        decide_recipe(site_id, row["version"], True, OWNER)
        create_watch(site_id, OWNER, Criteria())
        return get_run(collect_site(site_id, RecordedFetcher(pages)))


def peak_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # ru_maxrss is in bytes on macOS and in KiB on Linux.
    return peak * (1 if sys.platform == "darwin" else 1024) / 1_000_000


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m experiments.memory_check")
    parser.add_argument("--jobs", type=int, default=2000, help="how many invented jobs the site has")
    jobs = parser.parse_args(argv).jobs
    if jobs < 1:
        parser.error("--jobs must be at least 1")

    run = run_collection(jobs)
    peak = peak_mb()
    print(f"jobs: {jobs}")
    print(f"jobs seen: {run['seen_count']}")
    print(f"new jobs stored: {run['new_count']}")
    print(f"list pages read: {run['pages']}")
    print(f"job pages read: {run['requests'] - run['pages']}")
    print(f"bytes read: {run['bytes']}")
    print(f"peak memory MB: {peak:.1f}")
    print(f"limit MB: {LIMIT_MB}")
    if run["seen_count"] != jobs or run["new_count"] != jobs:
        print("the run did not read the whole site, so the number does not count", file=sys.stderr)
        return 1
    return 1 if peak > LIMIT_MB else 0


if __name__ == "__main__":
    raise SystemExit(main())
