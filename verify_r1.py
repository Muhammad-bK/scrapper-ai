"""Stage R1 check: one command that proves the whole pilot feature set works without the network
(ticket T-609, SDD 18).

    uv run python verify_r1.py

Prints `PASS <name>` or `FAIL <name>: <why>` for each check, then a summary line. Exits with 0 only
when every check passed. No network and no real AI: every page comes from the hand-written fixtures in
`data/fixtures/`, through `RecordedFetcher` or through the real `LiveFetcher` on a mock transport, and
every AI answer comes from `FakeAi` in `tests/fake_ai.py`. Name lookups and sockets are blocked, and the
real AI gateway and the live fetcher of every module are replaced by stand-ins that fail the check if
anything reaches them. No key is needed. Time is passed in explicitly; nothing waits for a clock.

Like `verify_s1.py` and `verify_s2.py`, the script makes its own throwaway database
`job_scraper_test_<random>` on `TEST_DATABASE_URL`, points `DATABASE_URL` at it for this process only,
and drops it at the end, also after a failure. It refuses to run against any database whose name does
not start with `job_scraper_test_`.
"""

import contextlib
import io
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

import src.assess
import src.collect
import src.repair
import src.sample
import src.setup_flow
from src import worker
from src.ai_policy import AiStep
from src.budget import create_attempt, month_totals
from src.budget_run import RunBudget
from src.cli import main as cli_main
from src.collect import collect_site
from src.config import get_settings, reset_settings_cache
from src.db import connection
from src.delivery import pull
from src.fetch import RETRY_WAITS, FetchError, LiveFetcher, RecordedFetcher
from src.migrate import migrate
from src.models import AttemptKind, Criteria, Reason, Recipe, RecipeOrigin, TaskKind, WatchStatus
from src.recipe_io import load_recipe_file
from src.recipes import decide_recipe, get_active_recipe, get_recipe, save_recipe
from src.repair import run_repair, start_repair
from src.replay import replay_all
from src.retention import apply_retention
from src.runs import get_run
from src.sample import sample_recipe
from src.scheduler import due_sites, schedule_next, site_interval, tick, write_heartbeat
from src.setup_flow import run_assessment, run_setup, start_setup
from src.sites import (
    create_site,
    create_watch,
    delete_watch,
    get_site,
    set_site_stopped,
    set_stop_all,
    update_watch,
)
from src.status import site_status
from src.tasks import complete, enqueue, get_task, open_task
from tests.fake_ai import FakeAi
from tests.test_isolation import (
    CASES,
    MISSING_ID,
    NOT_FOUND,
    NOT_OWNER_SCOPED,
    TOKEN,
    _all_routes,
    _snapshot,
)
from verify_s1 import TEST_DB_PREFIX, RefusedDatabase, checked_name, database_name, guard_database_url
from verify_s2 import fixture_pages
from verify_s2 import recipe as fixture_recipe

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "data" / "fixtures"

MODEL = "verify-model"
STRONG = "verify-model-strong"
OWNER = "owner-r1"
SECOND = "second-r1"
THIRD = "third-r1"
FOURTH = "fourth-r1"
GONE = "goneMARKER-r1"
ALICE = "aliceMARKER-r1"
BOB = "bobMARKER-r1"
CRITERIA_MARKER = "CRITERIAMARKER-r1-gone"
AUTH = {"Authorization": f"Bearer {TOKEN}"}  # the token the isolation cases send

# What this process runs with. Every setting the checks rely on is written out, so a local `.env`
# cannot change it.
TEST_ENV = {
    "SCRAPER_SERVICE_TOKENS": TOKEN,
    "SCRAPER_RUN_WORKER": "false",
    "SCRAPER_WORKERS": "2",
    "SCRAPER_CONTACT": "https://scraper.example.test/contact",
    "SCRAPER_MIN_INTERVAL_SECONDS": "2.0",
    "SCRAPER_DAILY_REQUEST_CAP": "2000",
    "SCRAPER_MAX_REDIRECTS": "5",
    "SCRAPER_SIZE_LIMIT": "300",
    "SCRAPER_MIN_DESCRIPTION_CHARS": "200",
    "SCRAPER_DEFAULT_INTERVAL_SECONDS": "21600",
    "GEMINI_API_KEY": "KEYMARKER-r1-not-a-real-key",
    "LLM_PROVIDER": "gemini",
    "LLM_MODEL": MODEL,
    "LLM_MODEL_STRONG": STRONG,
    "LLM_PRICE_INPUT_USD_PER_MTOK": "1.00",
    "LLM_PRICE_OUTPUT_USD_PER_MTOK": "2.00",
    "LLM_STRONG_PRICE_INPUT_USD_PER_MTOK": "2.00",
    "LLM_STRONG_PRICE_OUTPUT_USD_PER_MTOK": "4.00",
    "AI_CAP_ATTEMPT_USD": "0.50",
    "AI_CAP_SITE_MONTH_USD": "2.00",
    "AI_CAP_TOTAL_MONTH_USD": "10.00",
    "AI_MAX_CALLS": "8",
    "AI_MAX_FETCHES": "15",
    "AI_MAX_SECONDS": "900",
    "AI_MAX_OUTPUT_TOKENS": "4000",
}
DEFAULT_INTERVAL = 21600

QUILL_HOST = "work.quillfeather.example.test"
QUILL_URL = f"https://{QUILL_HOST}/team"
PUBLIC_IP = "93.184.216.34"  # a public address for the fake resolver; nothing is ever sent to it
WALL_NOW = 1_900_000_000.0

# What the checks hand to each other, and the start time every explicit time counts from.
state: dict[str, Any] = {}
START = datetime.now(UTC)
# Site id -> its fixture pages. The live fetcher stand-in answers from these for the worker.
SITE_PAGES: dict[int, dict[str, tuple[str, str]]] = {}
_client: Any = None


# --- No network and no real AI ---


def _no_network(*args: object, **kwargs: object) -> None:
    raise AssertionError("verify_r1 tried to use the network")


def _no_real_ai(*args: object, **kwargs: object) -> None:
    raise AssertionError("verify_r1 tried to make a real AI call")


def _fixture_live_fetcher(site_id: int, allowed_hosts: list[str], budget: RunBudget) -> RecordedFetcher:
    """Stands in for `LiveFetcher` in the modules the worker runs: the site's fixture pages, or a failure."""
    if site_id not in SITE_PAGES:
        raise AssertionError("verify_r1 tried to fetch a live page")
    return RecordedFetcher(SITE_PAGES[site_id], budget)


def block_network_and_ai() -> None:
    """No name lookup, no socket, no real AI call; live fetches answer from the fixtures only."""
    socket.getaddrinfo = _no_network
    socket.create_connection = _no_network
    src.setup_flow.generate_structured = _no_real_ai
    src.repair.generate_structured = _no_real_ai
    for module in (src.setup_flow, src.assess, src.collect, src.sample):
        module.LiveFetcher = _fixture_live_fetcher


# --- Helpers ---


def later(**delta: float) -> datetime:
    return START + timedelta(**delta)


def client() -> Any:
    """The API in this process. Without a `with` block the lifespan does not run: no worker starts."""
    global _client
    if _client is None:
        from fastapi.testclient import TestClient

        from src.api import app

        _client = TestClient(app)
    return _client


def live_site(name: str, host: str, owner: str = OWNER, criteria: Criteria | None = None) -> tuple[int, int]:
    """A copy of a fixture site on its own host: sampled, approved and watched. (site id, watch id)

    Every live recipe is sampled first, so it has recorded pages and a sample to replay (check 27).
    """
    pages = fixture_pages(name, host)
    recipe = fixture_recipe(name, host)
    site_id = create_site(recipe.start_urls[0], f"Invented {host}", [host])
    row = save_recipe(site_id, recipe, RecipeOrigin.HAND)
    sample = sample_recipe(site_id, row["version"], RecordedFetcher(pages))
    assert sample["summary"]["problems"] == [], f"the {name} sample has problems"
    decide_recipe(site_id, row["version"], True, owner)
    SITE_PAGES[site_id] = pages
    return site_id, create_watch(site_id, owner, criteria or Criteria())


def collect(site_id: int, now: datetime, pages: dict[str, tuple[str, str]] | None = None) -> dict:
    """Collect the site now with its current fixture pages, at the explicit time `now`."""
    return get_run(collect_site(site_id, RecordedFetcher(pages or SITE_PAGES[site_id]), now))


def edit_page(site_id: int, path: str, old: str, new: str) -> None:
    """Change one fixture page of the site, in memory. `old` must be on the page."""
    pages = SITE_PAGES[site_id]
    [url] = [url for url in pages if url.endswith(path)]
    content_type, body = pages[url]
    assert old in body, f"the fixture page {path} lost its text"
    pages[url] = (content_type, body.replace(old, new))


def vacancy(site_id: int, key: str) -> dict | None:
    with connection() as conn:
        return conn.execute(
            "SELECT * FROM vacancies WHERE site_id = %s AND vacancy_key = %s", (site_id, key)
        ).fetchone()


def site_value(site_id: int, column: str) -> Any:
    return get_site(site_id)[column]


def tables_holding(text: str) -> list[str]:
    """Every table with a row whose values hold `text` anywhere."""
    found = []
    with connection() as conn:
        tables = conn.execute(
            "SELECT table_name FROM information_schema.tables"
            " WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name"
        ).fetchall()
        for row in tables:
            query = sql.SQL("SELECT count(*) AS n FROM {} AS t WHERE strpos(row_to_json(t)::text, %s) > 0")
            if conn.execute(query.format(sql.Identifier(row["table_name"])), (text,)).fetchone()["n"]:
                found.append(row["table_name"])
    return found


def run_queued(task_id: int) -> dict:
    """Let the worker run queued tasks until this one has finished. Returns the task."""
    for _ in range(20):
        task = get_task(task_id)
        if task["state"] in ("done", "failed"):
            return task
        assert worker.work_once(), "the worker found nothing to run"
    raise AssertionError(f"task {task_id} did not finish")


def submit(found: Recipe) -> AiStep:
    return AiStep(action="submit_recipe", recipe=found)


def run_script(args: list[str], timeout: int) -> subprocess.CompletedProcess:
    """Run a command with the environment this script was started with, not its test settings."""
    return subprocess.run(
        [sys.executable, *args], cwd=ROOT, env=state["original_env"], capture_output=True, text=True,
        timeout=timeout, check=False,
    )


class FakeClock:
    """A clock that moves only when something sleeps on it."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class _RobotsAllowAll:
    def load(self, host: str) -> dict:
        return {"host": host, "status": 200, "body": "User-agent: *\nAllow: /\n"}

    def save(self, host: str, status: int, body: str) -> None:
        raise AssertionError("robots.txt should not be fetched here")


def _fake_resolver(host: str, port: int, type: int = 0) -> list[tuple]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, port))]


def mock_live_fetcher(
    site_id: int,
    special: dict[str, list[httpx.Response]] | None = None,
    after: Callable[[str], None] | None = None,
    budget: RunBudget | None = None,
) -> tuple[LiveFetcher, list[str], FakeClock]:
    """The real `LiveFetcher`, its answers from a mock transport over the site's fixture pages.

    `special` gives a URL its first answers in order; `after` is called with each URL once it was
    answered. Returns the fetcher, the URLs the transport received, and the fake clock.
    """
    pages = SITE_PAGES[site_id]
    queued = {url: list(answers) for url, answers in (special or {}).items()}
    served: list[str] = []
    clock = FakeClock()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET", f"the fetcher sent {request.method}"
        url = f"https://{request.headers['host']}{request.url.raw_path.decode('ascii')}"
        served.append(url)
        if queued.get(url):
            response = queued[url].pop(0)
        elif url in pages:
            content_type, body = pages[url]
            response = httpx.Response(200, headers={"Content-Type": content_type}, content=body.encode())
        else:
            response = httpx.Response(404, headers={"Content-Type": "text/html"}, content=b"")
        if after is not None:
            after(url)
        return response

    fetcher = LiveFetcher(
        site_id, get_site(site_id)["allowed_hosts"], budget,  # None: the run sets its own budget
        resolver=_fake_resolver, transport=httpx.MockTransport(handler), sleep=clock.sleep, clock=clock,
        wall_clock=lambda: WALL_NOW, robots_cache=_RobotsAllowAll(),
    )
    return fetcher, served, clock


def first_list_url(site_id: int) -> str:
    return next(url for url in SITE_PAGES[site_id] if url.endswith("/jobs?page=1"))


# --- The checks. Each returns None or raises AssertionError with a plain message. ---


def check_tick_and_worker() -> None:
    site_id, watch_id = live_site("simple_html", "tick.example.test")
    state.update(tick_site=site_id, tick_watch=watch_id)
    now = datetime.now(UTC) + timedelta(seconds=1)
    assert due_sites(now) == [site_id], f"due sites: {due_sites(now)}"
    assert tick(now) == 1, "one tick did not queue one collection"
    task = open_task(site_id, TaskKind.COLLECT)
    assert task is not None and task["state"] == "queued", "no collection was queued"
    assert tick(now) == 0, "a second tick queued the site again"
    done = run_queued(task["id"])
    assert done["state"] == "done", f"the task {done['state']}: {done['error']}"
    run = get_run(done["result"]["run_id"])
    assert run["outcome"] == "results" and run["new_count"] == 5, f"run: {run['outcome']}, {run['new_count']}"
    while worker.work_once():  # the daily retention task the tick queued too
        pass
    assert site_id not in due_sites(datetime.now(UTC)), "the site is still due after its run"


def check_interval() -> None:
    site_id = state["tick_site"]
    second = create_watch(site_id, SECOND, Criteria())
    third = create_watch(site_id, THIRD, Criteria())
    fourth = create_watch(site_id, FOURTH, Criteria())
    update_watch(second, SECOND, interval_seconds=7200)
    update_watch(third, THIRD, interval_seconds=14400)
    update_watch(fourth, FOURTH, interval_seconds=3600, status=WatchStatus.PAUSED)
    assert site_interval(site_id) == 7200, f"the interval is {site_interval(site_id)}, expected 7200"
    finished = later(hours=1)
    assert schedule_next(site_id, finished) == finished + timedelta(seconds=7200), "next run is not +2 h"
    update_watch(second, SECOND, status=WatchStatus.PAUSED)
    assert site_interval(site_id) == 14400, f"after a pause the interval is {site_interval(site_id)}"
    update_watch(third, THIRD, clear_interval=True)
    assert site_interval(site_id) == DEFAULT_INTERVAL, f"with no wish it is {site_interval(site_id)}"
    response = client().patch(f"/v1/watches/{third}", json={"owner_id": THIRD, "interval_seconds": 1800},
                              headers=AUTH)
    assert response.status_code == 400, f"a wish of 30 minutes answered {response.status_code}"
    try:
        for default, expected in (("60", 3600), ("2592000", 604800)):
            os.environ["SCRAPER_DEFAULT_INTERVAL_SECONDS"] = default
            reset_settings_cache()
            assert site_interval(site_id) == expected, f"default {default} gives {site_interval(site_id)}"
    finally:
        os.environ["SCRAPER_DEFAULT_INTERVAL_SECONDS"] = TEST_ENV["SCRAPER_DEFAULT_INTERVAL_SECONDS"]
        reset_settings_cache()
    for watch_id, owner in ((second, SECOND), (third, THIRD), (fourth, FOURTH)):
        assert delete_watch(watch_id, owner), "a watch could not be removed"
    schedule_next(site_id, later(hours=1))


def check_retry() -> None:
    site_id, _ = live_site("simple_html", "retry.example.test")
    state["retry_site"] = site_id
    url = first_list_url(site_id)
    busy = httpx.Response(503, headers={"Content-Type": "text/plain"})
    fetcher, served, clock = mock_live_fetcher(site_id, {url: [busy]})
    run = get_run(collect_site(site_id, fetcher, later(hours=1)))
    assert served.count(url) == 2, f"the first list page was asked for {served.count(url)} times"
    assert RETRY_WAITS[0] in clock.sleeps, f"no retry wait of {RETRY_WAITS[0]} s: {clock.sleeps}"
    assert run["outcome"] == "results", f"outcome is {run['outcome']} ({run['reason']})"
    counts = (run["seen_count"], run["new_count"])
    assert counts == (5, 5), f"seen and new are {counts}, expected 5 and 5"


def check_long_retry_after() -> None:
    site_id = state["retry_site"]
    url = first_list_url(site_id)
    budget = RunBudget(fixture_recipe("simple_html").limits)
    slow = httpx.Response(429, headers={"Content-Type": "text/plain", "Retry-After": "300"})
    fetcher, served, clock = mock_live_fetcher(site_id, {url: [slow]}, budget=budget)
    try:
        fetcher.get(url)
    except FetchError as error:
        assert error.reason == Reason.RATE_LIMITED, f"the reason is {error.reason}"
    else:
        raise AssertionError("a Retry-After of 300 seconds did not end the request")
    assert served == [url] and clock.sleeps == [], f"asked {len(served)} times, waited {clock.sleeps}"
    short = httpx.Response(429, headers={"Content-Type": "text/plain", "Retry-After": "30"})
    limits = fixture_recipe("simple_html").limits
    fetcher, served, clock = mock_live_fetcher(site_id, {url: [short]}, budget=RunBudget(limits))
    assert fetcher.get(url).status == 200, "a Retry-After of 30 seconds was not waited out"
    assert served == [url, url] and 30.0 in clock.sleeps, f"the short wait was not obeyed: {clock.sleeps}"


def check_three_failures() -> None:
    site_id, _ = live_site("simple_html", "streak.example.test")
    state["streak_site"] = site_id
    assert collect(site_id, later())["outcome"] == "results", "the first run did not give results"
    broken = dict(SITE_PAGES[site_id])
    url = first_list_url(site_id)
    broken[url] = (broken[url][0], broken[url][1].replace('<table id="results">', "<table>"))
    for hour in (1, 2, 3):
        run = collect(site_id, later(hours=hour), broken)
        assert run["outcome"] == "total_failure", f"broken run {hour} is {run['outcome']}"
        expected = "active" if hour < 3 else "needs_attention"
        now_state = site_value(site_id, "state")
        assert now_state == expected, f"after {hour} failures the site is {now_state}"
    assert site_value(site_id, "consecutive_failures") == 3, "the streak is not 3"
    retry_at = later(hours=3) + timedelta(days=1)
    next_run = site_value(site_id, "next_run_at")
    assert next_run == retry_at, f"the retry is at {next_run}, not one day after the third failure"
    assert site_id not in due_sites(retry_at - timedelta(hours=1)), "the site is due before a day passed"
    assert site_id in due_sites(retry_at), "the site is not due one day later"


def check_one_good_run() -> None:
    site_id = state["streak_site"]
    finished = later(hours=3, days=1)
    run = collect(site_id, finished)
    assert run["outcome"] == "results", f"the good run is {run['outcome']} ({run['reason']})"
    site = get_site(site_id)
    assert (site["state"], site["consecutive_failures"], site["state_reason"]) == ("active", 0, None), (
        f"the site is {site['state']}, {site['consecutive_failures']} failures"
    )
    assert site["next_run_at"] == finished + timedelta(seconds=DEFAULT_INTERVAL), "next run is not +6 h"
    state["streak_finished"] = finished


def check_changed_title() -> None:
    site_id, watch_id = live_site("simple_html", "life.example.test")
    state.update(life_site=site_id, life_watch=watch_id)
    assert collect(site_id, later())["new_count"] == 5, "the first run did not store five jobs"
    cursor = pull(watch_id, OWNER, 0).cursor
    edit_page(site_id, "/jobs?page=1", "Senior Data Engineer", "Senior Data Platform Engineer")
    run = collect(site_id, later(hours=1))
    assert run["changed_count"] == 1, f"changed_count is {run['changed_count']}"
    result = pull(watch_id, OWNER, cursor)
    sent = [(row["vacancy_key"], row["event"], row["changed_fields"], row["title"])
            for row in result.vacancies]
    assert sent == [("id:102", "changed", ["title"], "Senior Data Platform Engineer")], f"sent: {sent}"
    state["life_cursor"] = result.cursor


def check_changed_description() -> None:
    site_id, watch_id = state["life_site"], state["life_watch"]
    edit_page(site_id, "/job/101", "small bakeries", "small bakeries and cafes")
    run = collect(site_id, later(days=8))  # every full job is due for its weekly read again
    assert run["outcome"] == "results" and run["changed_count"] == 0, f"changed_count {run['changed_count']}"
    assert "and cafes" in vacancy(site_id, "id:101")["description"], "the new description was not read"
    result = pull(watch_id, OWNER, state["life_cursor"])
    assert result.vacancies == [] and result.cursor == state["life_cursor"], "the job was delivered again"


def check_closed() -> None:
    site_id, watch_id = state["life_site"], state["life_watch"]
    row_104 = '<tr class="job-row"><td><a class="job-link" href="/job/104">'
    pages = SITE_PAGES[site_id]
    [list_2] = [url for url in pages if url.endswith("/jobs?page=2")]
    state["life_list_2"] = pages[list_2]
    body = pages[list_2][1]
    start = body.index(row_104)
    pages[list_2] = (pages[list_2][0], body[:start] + body[body.index("</tr>", start) + 5:])
    first = collect(site_id, later(days=8, hours=1))
    assert first["complete"] is True, f"the first run without the job is {first['outcome']}"
    assert vacancy(site_id, "id:104")["status"] == "open", "one complete miss closed the job"
    second = collect(site_id, later(days=8, hours=2))
    assert second["complete"] is True and second["closed_count"] == 1, f"closed {second['closed_count']}"
    result = pull(watch_id, OWNER, state["life_cursor"])
    sent = [(row["vacancy_key"], row["event"]) for row in result.vacancies]
    assert sent == [("id:104", "closed")], f"sent: {sent}"
    state["life_cursor"] = result.cursor


def check_incomplete_keeps_open() -> None:
    site_id = state["life_site"]
    pages = SITE_PAGES[site_id]
    [list_2] = [url for url in pages if url.endswith("/jobs?page=2")]
    kept = pages.pop(list_2)  # the second list page cannot be read: the runs are not complete
    try:
        for hour in (3, 4):
            run = collect(site_id, later(days=8, hours=hour))
            assert (run["outcome"], run["complete"]) == ("partial_coverage", False), (
                f"run is {run['outcome']}, complete {run['complete']}"
            )
    finally:
        pages[list_2] = kept
    row = vacancy(site_id, "id:105")
    assert (row["status"], row["missed_runs"]) == ("open", 0), f"job 105 is {row['status']}"


def check_reopened() -> None:
    site_id, watch_id = state["life_site"], state["life_watch"]
    pages = SITE_PAGES[site_id]
    [list_2] = [url for url in pages if url.endswith("/jobs?page=2")]
    pages[list_2] = state["life_list_2"]
    run = collect(site_id, later(days=8, hours=5))
    assert run["outcome"] == "results", f"outcome is {run['outcome']}"
    assert vacancy(site_id, "id:104")["status"] == "open", "the job did not open again"
    result = pull(watch_id, OWNER, state["life_cursor"])
    sent = [(row["vacancy_key"], row["event"]) for row in result.vacancies]
    assert sent == [("id:104", "reopened")], f"sent: {sent}"


def _detail_reads(site_id: int, now: datetime) -> list[str]:
    fetcher = RecordedFetcher(SITE_PAGES[site_id])
    run = get_run(collect_site(site_id, fetcher, now))
    assert run["outcome"] == "results", f"outcome is {run['outcome']}"
    return sorted(url.rsplit("/", 1)[1] for url in fetcher.requested if "/job/" in url)


def check_weekly_reread() -> None:
    site_id, _ = live_site("simple_html", "reread.example.test")
    assert _detail_reads(site_id, later()) == ["101", "102", "103", "104", "105"], "the first run read wrong"
    # 105 is held back as incomplete, and an incomplete job is tried on every run.
    early = _detail_reads(site_id, later(days=6, hours=23))
    assert early == ["105"], f"before 7 days the run read {early}"
    due = _detail_reads(site_id, later(days=7, hours=1))
    assert due == ["101", "102", "103", "104", "105"], f"after 7 days the run read {due}"


def check_retention() -> None:
    site_id, _ = live_site("simple_html", "keep.example.test")
    base = START - timedelta(days=500)  # far in the past, so retention's cut-offs miss today's runs and tasks
    collect(site_id, base)
    edit_page(site_id, "/jobs?page=1", '<a class="job-link" href="/job/101">', '<a class="other" href="/x">')
    collect(site_id, base + timedelta(hours=1))
    collect(site_id, base + timedelta(hours=2))
    set_site_stopped(site_id, True)  # its next run lies in the past: keep it out of the scheduler
    closed = vacancy(site_id, "id:101")
    assert closed["status"] == "closed", f"job 101 is {closed['status']}"
    closed_at = closed["closed_at"]

    apply_retention(closed_at + timedelta(days=89))
    row = vacancy(site_id, "id:101")
    assert row["description"] and row["text_removed_at"] is None, "text was removed before 90 days"
    apply_retention(closed_at + timedelta(days=91))
    row = vacancy(site_id, "id:101")
    assert row is not None and row["description"] is None, "text was kept after 90 days"
    assert row["text_removed_at"] is not None, "text_removed_at is not set"
    assert vacancy(site_id, "id:102")["description"], "an open job lost its text"
    apply_retention(closed_at + timedelta(days=364))
    assert vacancy(site_id, "id:101") is not None, "the row was removed before 12 months"
    apply_retention(closed_at + timedelta(days=366))
    assert vacancy(site_id, "id:101") is None, "the row was kept after 12 months"
    assert vacancy(site_id, "id:102") is not None, "an open job was removed"


def check_kill_switches() -> None:
    site_id, _ = live_site("simple_html", "switch.example.test")
    far = later(days=30)
    for name, on, off in (
        ("site", lambda: set_site_stopped(site_id, True), lambda: set_site_stopped(site_id, False)),
        ("service", lambda: set_stop_all(True), lambda: set_stop_all(False)),
    ):
        on()
        try:
            assert site_id not in due_sites(far), f"the {name} switch left the site due"
            fetcher = RecordedFetcher(SITE_PAGES[site_id])
            run = get_run(collect_site(site_id, fetcher, later()))
            assert (run["outcome"], run["reason"]) == ("skipped", "kill_switch"), f"{name}: {run['outcome']}"
            assert fetcher.requested == [], f"the {name} switch let a request through"
        finally:
            off()
        assert site_id in due_sites(far), f"after the {name} switch the site is not due"

    assert collect(site_id, later(hours=1))["outcome"] == "results", "the normal run failed"
    with connection() as conn:
        conn.execute("UPDATE vacancies SET missed_runs = 1 WHERE site_id = %s", (site_id,))
    first = first_list_url(site_id)
    fetcher, served, _ = mock_live_fetcher(site_id, after=lambda url: url == first and set_stop_all(True))
    try:
        run = get_run(collect_site(site_id, fetcher, later(hours=2)))
    finally:
        set_stop_all(False)
    assert served == [first], f"the stopped run asked for {len(served)} pages"
    assert (run["outcome"], run["reason"], run["complete"]) == ("partial_coverage", "kill_switch", False), (
        f"run is {run['outcome']} ({run['reason']})"
    )
    with connection() as conn:
        closed = conn.execute(
            "SELECT count(*) AS n FROM vacancies WHERE site_id = %s AND status = 'closed'", (site_id,)
        ).fetchone()["n"]
    assert closed == 0, f"the stopped run closed {closed} jobs"


def check_pause() -> None:
    site_id, watch_id = live_site("simple_html", "pause.example.test")
    state["pause_site"] = site_id
    other = create_watch(site_id, SECOND, Criteria())
    far = later(days=30)
    update_watch(other, SECOND, status=WatchStatus.PAUSED)
    assert site_value(site_id, "state") == "active", "pausing one of two watches paused the site"
    update_watch(watch_id, OWNER, status=WatchStatus.PAUSED)
    assert site_value(site_id, "state") == "paused", f"the site is {site_value(site_id, 'state')}"
    assert site_id not in due_sites(far), "a paused site is still due"
    update_watch(watch_id, OWNER, status=WatchStatus.ACTIVE)
    resumed = site_value(site_id, "state")
    assert resumed == "active", f"after resuming the site is {resumed}"
    assert site_id in due_sites(far), "the resumed site is not due"


def check_remove_watch() -> None:
    site_id = state["pause_site"]
    watch_id = create_watch(site_id, THIRD, Criteria(role_keywords=[CRITERIA_MARKER]))
    assert tables_holding(CRITERIA_MARKER) == ["watches"], "the criteria were not stored"
    response = client().delete(f"/v1/watches/{watch_id}", params={"owner_id": THIRD}, headers=AUTH)
    assert response.status_code == 204, f"DELETE answered {response.status_code}"
    left = tables_holding(CRITERIA_MARKER)
    assert left == [], f"the criteria are still in {left}"


def check_owner_removal() -> None:
    site_id, _ = live_site("simple_html", "gone.example.test", owner=GONE)
    create_watch(state["life_site"], GONE, Criteria(role_keywords=["Engineer"]))
    create_attempt(site_id, AttemptKind.REPAIR, Decimal("0.10"), GONE, f"a hint from {GONE}")
    held = tables_holding(GONE)
    assert held == ["ai_attempts", "recipes", "watches"], f"the owner id was stored in {held}"
    response = client().delete(f"/v1/owners/{GONE}", headers=AUTH)
    assert response.status_code == 200, f"DELETE answered {response.status_code}"
    body = response.json()
    assert (body["watches_deleted"], body["sites_retired"]) == (2, 1), f"answer: {body}"
    left = tables_holding(GONE)
    assert left == [], f"the owner id is still in {left}"


def check_isolation() -> None:
    criteria = Criteria(role_keywords=["Working Student"])
    site_id, watch_id = live_site("simple_html", "alice.example.test", owner=ALICE, criteria=criteria)
    create_watch(state["tick_site"], BOB, Criteria())
    run = collect(site_id, later())
    proposed = save_recipe(site_id, fixture_recipe("simple_html", "alice.example.test"), RecipeOrigin.HAND)
    task_id = enqueue(TaskKind.ASSESS, site_id)
    complete(task_id, {"done": True})
    attempt_id = create_attempt(site_id, AttemptKind.SETUP, Decimal("0.10"), ALICE, None)
    body = fixture_recipe("simple_html", "alice.example.test").model_dump(mode="json", exclude_none=True)
    alice = {
        "site": site_id, "watch": watch_id, "version": 1, "proposed": proposed["version"], "run": run["id"],
        "task": task_id, "attempt": attempt_id,
        "recipe": body,
        "url": get_site(site_id)["url"],
    }
    missing = {**alice, **{key: MISSING_ID for key in ("site", "watch", "version", "proposed", "run",
                                                       "task", "attempt")}}
    listed = set(CASES) | set(NOT_OWNER_SCOPED)
    uncovered = sorted(route for route in _all_routes() if route not in listed)
    assert uncovered == [], f"routes without an isolation case: {uncovered}"
    for (method, path), case in CASES.items():
        before = _snapshot()
        theirs = case.request(client(), method, alice, BOB)
        assert (theirs.status_code, theirs.json()) == (404, NOT_FOUND), (
            f"{method} {path}: {theirs.status_code}"
        )
        gone = case.request(client(), method, missing, BOB)
        assert (gone.status_code, gone.json()) == (404, NOT_FOUND), (
            f"{method} {path} with missing ids: {gone.status_code}"
        )
        assert _snapshot() == before, f"{method} {path} by another owner changed data"
    assert len(CASES) >= 20, f"only {len(CASES)} owner-scoped routes were tried"


class _Overlap:
    """A slow stand-in handler that records how many tasks run at once, overall and per site."""

    def __init__(self, seconds: float = 0.3) -> None:
        self.seconds = seconds
        self.lock = threading.Lock()
        self.running: dict[int | None, int] = {}
        self.highest = 0
        self.highest_per_site = 0

    def __call__(self, task: dict) -> dict:
        site = task["site_id"]
        with self.lock:
            self.running[site] = self.running.get(site, 0) + 1
            self.highest = max(self.highest, sum(self.running.values()))
            if site is not None:
                self.highest_per_site = max(self.highest_per_site, self.running[site])
        time.sleep(self.seconds)
        with self.lock:
            self.running[site] -= 1
        return {"ok": True}


def check_worker_limits() -> None:
    sites = [create_site(f"https://w{n}.example.test/jobs", f"Invented W{n}", []) for n in range(1, 5)]
    task_ids = [enqueue(TaskKind.COLLECT, site_id) for site_id in sites]
    task_ids.append(enqueue(TaskKind.SAMPLE, sites[0], {"version": 1}))  # a second task for one site
    overlap = _Overlap()
    saved = dict(worker.HANDLERS)
    worker.HANDLERS.update({kind: overlap for kind in saved})
    set_stop_all(True)  # the scheduler thread queues no collection meanwhile
    try:
        threads, stop = worker.start_in_background()
        try:
            assert len(threads) == 3, f"{len(threads) - 1} workers started, expected 2"
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if all(get_task(task_id)["state"] == "done" for task_id in task_ids):
                    break
                # A task sent back because its site was busy waits 60 seconds: bring it forward.
                with connection() as conn:
                    conn.execute(
                        "UPDATE tasks SET run_after = now() WHERE state = 'queued' AND id = ANY(%s)",
                        (task_ids,),
                    )
                time.sleep(0.2)
        finally:
            worker.stop_background(threads, stop)
    finally:
        worker.HANDLERS.clear()
        worker.HANDLERS.update(saved)
        set_stop_all(False)
    states = [get_task(task_id)["state"] for task_id in task_ids]
    assert states == ["done"] * 5, f"task states: {states}"
    assert overlap.highest == 2, f"at most {overlap.highest} tasks ran at once, expected 2"
    assert overlap.highest_per_site == 1, f"{overlap.highest_per_site} tasks ran at once for one site"


def check_rollback() -> None:
    site_id, _ = live_site("simple_html", "roll.example.test")
    pages = SITE_PAGES[site_id]
    second = save_recipe(site_id, fixture_recipe("simple_html", "roll.example.test"), RecipeOrigin.HAND)
    sample_recipe(site_id, second["version"], RecordedFetcher(pages))
    decide_recipe(site_id, second["version"], True, OWNER)
    assert get_active_recipe(site_id)["version"] == 2, "version 2 is not live"
    response = client().post(f"/v1/sites/{site_id}/recipes/1/rollback", json={"owner_id": OWNER},
                             headers=AUTH)
    assert response.status_code == 200, f"the rollback answered {response.status_code}"
    assert (get_recipe(site_id, 1)["state"], get_recipe(site_id, 2)["state"]) == ("active", "superseded"), (
        "the versions did not swap"
    )
    task = run_queued(response.json()["task_id"])
    run = get_run(task["result"]["run_id"])
    assert run["recipe_id"] == get_recipe(site_id, 1)["id"], "the next collection did not use version 1"
    assert run["outcome"] == "results", f"the collection gave {run['outcome']}"


def check_repair_keeps_old_and_keys() -> None:
    needs_ai = fixture_pages("needs_ai")
    changed = fixture_pages("changed_site")
    site_id = create_site(QUILL_URL, "Invented Quillfeather Studio", [])
    state["quill_site"] = site_id
    create_watch(site_id, OWNER, Criteria())
    assert run_assessment(site_id, RecordedFetcher(needs_ai))["recipe_version"] is None, "plain analysis won"
    attempt_id, setup_task = start_setup(site_id, OWNER, Decimal("0.50"), None)
    fake = FakeAi([submit(fixture_recipe("needs_ai"))])
    result = run_setup(attempt_id, RecordedFetcher(needs_ai), generate=fake)
    complete(setup_task, result)
    decide_recipe(site_id, 1, True, OWNER)
    first = collect(site_id, later(), needs_ai)
    assert first["new_count"] == 6, f"the first collection stored {first['new_count']} jobs"
    keys = sorted(vacancy_row["vacancy_key"] for vacancy_row in _site_vacancies(site_id))
    broken = collect(site_id, later(hours=1), changed)
    assert broken["reason"] == "structure_changed", f"the redesigned site gave {broken['reason']}"

    new_recipe = load_recipe_file(FIXTURES / "changed_site" / "recipe_new.yaml")
    attempt_id, repair_task = start_repair(site_id, OWNER, Decimal("0.50"), None)
    repaired = run_repair(attempt_id, RecordedFetcher(changed), generate=FakeAi([submit(new_recipe)]))
    complete(repair_task, repaired)
    assert (repaired["state"], repaired["recipe_version"]) == ("succeeded", 2), f"repair: {repaired}"
    assert get_recipe(site_id, 1)["state"] == "active" and get_recipe(site_id, 2)["state"] == "proposed", (
        "the old recipe is not live while the new one waits"
    )
    waiting = collect(site_id, later(hours=2), changed)
    assert waiting["recipe_id"] == get_recipe(site_id, 1)["id"], "a collection used the unapproved recipe"

    SITE_PAGES[site_id] = changed
    response = client().post(f"/v1/sites/{site_id}/recipes/2/decision",
                             json={"owner_id": OWNER, "approve": True}, headers=AUTH)
    assert response.status_code == 200, f"the approval answered {response.status_code}"
    run = get_run(run_queued(response.json()["task_id"])["result"]["run_id"])
    assert run["recipe_id"] == get_recipe(site_id, 2)["id"], "the collection did not use version 2"
    assert (run["outcome"], run["seen_count"], run["new_count"]) == ("results", 6, 0), (
        f"run: {run['outcome']}, seen {run['seen_count']}, new {run['new_count']}"
    )
    after = sorted(vacancy_row["vacancy_key"] for vacancy_row in _site_vacancies(site_id))
    assert after == keys, f"the vacancy keys changed: {keys} -> {after}"


def _site_vacancies(site_id: int) -> list[dict]:
    with connection() as conn:
        return conn.execute("SELECT * FROM vacancies WHERE site_id = %s ORDER BY id", (site_id,)).fetchall()


def check_continuity_refuses() -> None:
    site_id = state["quill_site"]
    wrong = load_recipe_file(FIXTURES / "changed_site" / "recipe_wrong_keys.yaml")
    fake = FakeAi([submit(wrong)])
    attempt_id, task_id = start_repair(site_id, OWNER, Decimal("0.50"), None)
    result = run_repair(attempt_id, RecordedFetcher(fixture_pages("changed_site")), generate=fake)
    complete(task_id, result)
    assert result["state"] == "stopped_at_cap" and result["recipe_version"] is None, f"result: {result}"
    assert get_recipe(site_id, 3) is None, "a recipe with other keys was proposed"
    assert get_active_recipe(site_id)["version"] == 2, "the live recipe changed"
    with connection() as conn:
        row = conn.execute("SELECT report FROM ai_attempts WHERE id = %s", (attempt_id,)).fetchone()
    report = row["report"]
    outcomes = {step["outcome"] for step in report["steps"]}
    assert outcomes == {"checks_failed"}, f"step outcomes: {outcomes}"
    assert len(fake.prompts) > 1 and "continuity" in fake.prompts[1], "the AI was not told about continuity"


def check_site_status() -> None:
    site_id = state["streak_site"]
    response = client().get(f"/v1/sites/{site_id}", params={"owner_id": OWNER}, headers=AUTH)
    assert response.status_code == 200, f"GET site answered {response.status_code}"
    body = response.json()
    assert body["state"] == "active", f"state is {body['state']}"
    assert body["last_run"] and body["last_run"]["outcome"] == "results", "the last outcome is missing"
    assert body["last_success_at"] is not None, "the last success is missing"
    next_run = datetime.fromisoformat(body["next_run_at"])
    assert next_run == state["streak_finished"] + timedelta(seconds=DEFAULT_INTERVAL), f"next run {next_run}"
    assert body["overdue"] is False, "a site with its next run ahead is overdue"
    late = site_status(site_id, OWNER, next_run + timedelta(seconds=DEFAULT_INTERVAL, minutes=1))
    assert late["overdue"] is True, "a site more than one interval late is not overdue"


def check_held_back() -> None:
    site_id = state["life_site"]
    watch_id = create_watch(site_id, FOURTH, Criteria(role_keywords=["Working Student"]))
    held = client().get(f"/v1/watches/{watch_id}/held-back", params={"owner_id": FOURTH}, headers=AUTH)
    pulled = client().get(f"/v1/watches/{watch_id}/vacancies", params={"owner_id": FOURTH}, headers=AUTH)
    assert held.status_code == pulled.status_code == 200, f"answers {held.status_code}, {pulled.status_code}"
    held, pulled = held.json(), pulled.json()
    coverage = pulled["coverage"]
    assert held["total"] == coverage["held_back"] == len(held["items"]) > 0, (
        f"held-back total {held['total']}, coverage {coverage['held_back']}"
    )
    assert coverage["matched"] + coverage["held_back"] == coverage["collected"], f"coverage: {coverage}"
    sent = {row["title"] for row in pulled["vacancies"]}
    assert len(sent) == coverage["matched"] > 0, f"{len(sent)} sent, matched {coverage['matched']}"
    assert sent.isdisjoint(item["title"] for item in held["items"]), "a title is both sent and held back"


def check_costs() -> None:
    site_id = state["quill_site"]
    response = client().get("/v1/costs", params={"owner_id": OWNER}, headers=AUTH)
    assert response.status_code == 200, f"GET costs answered {response.status_code}"
    body = response.json()
    month = month_totals(site_id)
    assert body["month"] == month["month"], f"the month is {body['month']}"
    [row] = [row for row in body["sites"] if row["site_id"] == site_id]
    assert row["calls"] == month["calls"] >= 10, f"{row['calls']} calls shown, {month['calls']} made"
    assert Decimal(str(row["spent_usd"])) == month["spent_usd"].quantize(Decimal("0.0001")) > 0, (
        f"the site spent {row['spent_usd']}"
    )
    service = month_totals()["spent_usd"].quantize(Decimal("0.0001"))
    shown = Decimal(str(body["service_spent_usd"]))
    assert shown == service, f"the service spent {shown}, expected {service}"
    assert Decimal(str(body["site_cap_usd"])) == Decimal("2.00"), "the site cap is not shown"
    others = client().get("/v1/costs", params={"owner_id": BOB}, headers=AUTH).json()
    assert site_id not in [row["site_id"] for row in others["sites"]], "another owner sees the site's cost"


def check_full_health() -> None:
    try:
        os.environ["SCRAPER_RUN_WORKER"] = "true"
        reset_settings_cache()
        write_heartbeat(datetime.now(UTC) - timedelta(minutes=10))
        stale = client().get("/v1/health/full", headers=AUTH).json()
        write_heartbeat(datetime.now(UTC))
        fresh = client().get("/v1/health/full", headers=AUTH).json()
    finally:
        os.environ["SCRAPER_RUN_WORKER"] = TEST_ENV["SCRAPER_RUN_WORKER"]
        reset_settings_cache()
    assert stale["status"] == "degraded", f"a stale scheduler gives {stale['status']}"
    assert any(problem.startswith("The scheduler has not reported") for problem in stale["problems"]), (
        f"problems: {stale['problems']}"
    )
    assert not any("scheduler" in problem for problem in fresh["problems"]), f"fresh: {fresh['problems']}"


def check_replay() -> None:
    results = replay_all()
    with connection() as conn:
        live = conn.execute("SELECT count(*) AS n FROM recipes WHERE state = 'active'").fetchone()["n"]
    assert len(results) == live >= 10, f"{len(results)} replays for {live} live recipes"
    bad = [f"site {r['site_id']}: {'; '.join(r['differences'])}" for r in results if not r["ok"]]
    assert bad == [], f"replay differs: {bad}"
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli_main(["replay"])
    assert code == 0, f"the replay command exited with {code}"
    assert len(out.getvalue().splitlines()) == live, "the command did not print one line per recipe"


NO_AI_MODULES = (
    "src.collect", "src.engine", "src.fetch", "src.vacancies", "src.runs", "src.matching", "src.scheduler",
    "src.retention", "src.replay",
)


def check_no_ai_imports() -> None:
    result = run_script(["-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_import_rules.py"], 300)
    last = (result.stdout.strip().splitlines() or [""])[-1]
    assert result.returncode == 0, f"the import rules failed: {last}"
    assert " passed" in last and "failed" not in last and "skipped" not in last, f"pytest said: {last}"
    for module in NO_AI_MODULES:
        loaded = run_script(["-c", f"import sys, {module}; print('src.llm' in sys.modules)"], 60)
        assert loaded.returncode == 0, f"{module} could not be imported"
        assert loaded.stdout.strip() == "False", f"importing {module} loads src.llm"


def check_stages() -> None:
    for script, timeout in (("verify_s1.py", 600), ("verify_s2.py", 900)):
        result = run_script([script], timeout)
        last = (result.stdout.strip().splitlines() or [""])[-1]
        assert result.returncode == 0, f"{script} exited with {result.returncode}: {last}"
        passed = re.match(r"(\d+) of (\d+) checks passed", last)
        assert passed and passed.group(1) == passed.group(2), f"{script} said: {last}"


CHECKS: list[tuple[str, Callable[[], None]]] = [
    ("a due site is queued by one tick and collected by the worker", check_tick_and_worker),
    ("the interval follows the shortest active wish, inside 1 hour to 7 days", check_interval),
    ("a passing error is retried and the run still succeeds", check_retry),
    ("a Retry-After above 120 seconds ends the request at once", check_long_retry_after),
    ("three failed runs give needs_attention, retried one day later", check_three_failures),
    ("one good run gives active again", check_one_good_run),
    ("a changed title is delivered as changed with changed_fields", check_changed_title),
    ("a changed description alone is not delivered again", check_changed_description),
    ("a job missing from two complete runs is delivered as closed", check_closed),
    ("a job missing from incomplete runs stays open", check_incomplete_keeps_open),
    ("a returning job is delivered as reopened", check_reopened),
    ("a full job is read again after 7 days, and not before", check_weekly_reread),
    ("text goes 90 days after closing, the row after 12 months", check_retention),
    ("both switches stop collection, and a running one stops at its next page", check_kill_switches),
    ("pausing the last watch pauses the site, resuming brings it back", check_pause),
    ("removing a watch deletes its criteria", check_remove_watch),
    ("a removed owner's id is nowhere in the database", check_owner_removal),
    ("another owner gets not found on every owner-scoped route", check_isolation),
    ("two tasks run at most at once, never two for one site", check_worker_limits),
    ("rollback makes the earlier version live again", check_rollback),
    ("a repair keeps the old recipe live until approval, and the keys", check_repair_keeps_old_and_keys),
    ("a repair that changes the keys is refused by the continuity check", check_continuity_refuses),
    ("the site status shows state, last outcome, last success, next run and overdue", check_site_status),
    ("held-back titles add up with the coverage count", check_held_back),
    ("the cost call shows per-site and monthly spending", check_costs),
    ("the full health call reports a stale scheduler as degraded", check_full_health),
    ("replay of every live recipe is ok", check_replay),
    ("no collection, scheduler or retention code imports the AI gateway", check_no_ai_imports),
    ("stages S1 and S2 still pass", check_stages),
]


def run_checks() -> int:
    """Run every check in order and print one line each. Returns how many passed."""
    passed = 0
    for name, check in CHECKS:
        try:
            guard_database_url()
            check()
        except AssertionError as exc:
            print(f"FAIL {name}: {exc}", flush=True)
            continue
        except RefusedDatabase:
            raise
        except Exception as exc:  # reported as a FAIL line, never hidden: the exit code is 1
            print(f"FAIL {name}: {type(exc).__name__}: {exc}", flush=True)
            continue
        print(f"PASS {name}", flush=True)
        passed += 1
    return passed


def main() -> int:
    state["original_env"] = dict(os.environ)  # what the sub-processes of checks 28 and 29 get
    os.environ.update(TEST_ENV)  # this process only
    reset_settings_cache()
    server = get_settings().test_database_url
    name = checked_name(TEST_DB_PREFIX + secrets.token_hex(6))
    address = make_conninfo(server, dbname=name)
    checked_name(database_name(address))
    with psycopg.connect(server, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        os.environ["DATABASE_URL"] = address
        reset_settings_cache()
        guard_database_url()
        migrate()
        block_network_and_ai()
        passed = run_checks()
    finally:
        reset_settings_cache()
        with psycopg.connect(server, autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(checked_name(name)))
            )
            left = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
    if left is not None:
        print(f"FAIL database {name} was not dropped", flush=True)
        return 1
    total = len(CHECKS)
    print(f"{passed} of {total} checks passed (database {name} created and dropped)", flush=True)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
