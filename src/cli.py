"""Operator commands: run the whole pipeline from a terminal, with no service running (SDD 2, 10.1).

Run with `uv run python -m src.cli <command> [options]`. The commands call the Python functions
directly, never the HTTP API. Every command works on the database that `DATABASE_URL` names.
"""

import argparse
import json
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path

from pydantic import ValidationError

from src import worker
from src.budget import attempt_spent
from src.budget_run import RunBudget
from src.collect import collect_site
from src.config import PROJECT_ROOT, get_settings
from src.delivery import pull
from src.fetch import FetchError, LiveFetcher
from src.identity import normalize_site_url
from src.logsafe import scrub
from src.migrate import migrate
from src.models import Criteria, Limits, RecipeOrigin
from src.recipe_io import load_recipe_file
from src.recipes import (
    decide_recipe,
    failed_checks,
    get_active_recipe,
    get_recipe,
    rollback_recipe,
    save_recipe,
)
from src.repair import run_repair, start_repair
from src.replay import replay_all, replay_recipe
from src.runs import get_run
from src.sample import sample_recipe
from src.setup_flow import run_assessment, run_setup, start_setup
from src.sites import create_site, create_watch, get_site, set_site_stopped, set_stop_all
from src.tasks import complete, fail

# Real pages may be written only here. The folder is git-ignored (AGENTS.md 17).
RECORDED_DIR = PROJECT_ROOT / "data" / "recorded"
_CRITERIA_MAX_BYTES = 100_000
_SAVE_PAGE_LIMITS = Limits(max_pages=1, max_requests=5, max_megabytes=10, max_seconds=60)


class NotFound(Exception):
    """An unknown site, watch or version. Printed as `error: not found`."""


def _line(text: object) -> str:
    """One printable line. Text may come from a web page, so no control codes reach the terminal."""
    printable = "".join(char if char.isprintable() else " " for char in str(text))
    return " ".join(printable.split())


def _json(value: object) -> str:
    # ensure_ascii escapes every control code, so page text cannot steer the terminal.
    return json.dumps(value, indent=2, default=str)


def _site(site_id: int) -> dict:
    site = get_site(site_id)
    if site is None:
        raise NotFound
    return site


def _recipe(site_id: int, version: int) -> dict:
    _site(site_id)
    row = get_recipe(site_id, version)
    if row is None:
        raise NotFound
    return row


def _need_contact() -> None:
    """The live fetcher sends this in its User-Agent and refuses to fetch without it."""
    if not (get_settings().scraper_contact or "").strip():
        raise ValueError("SCRAPER_CONTACT is not set")


@contextmanager
def _site_locked(site_id: int) -> Iterator[None]:
    """Hold the site's lock, the same one the worker takes, for the whole command (T-512).

    A busy site becomes a ValueError, which `main` prints as an error line and exit code 1.
    """
    with worker.site_lock(site_id) as taken:
        if not taken:
            raise ValueError("this site is busy, try again in a minute")
        yield


# --- Commands. Each takes the parsed arguments and returns an exit code. ---


def add_site(args: argparse.Namespace) -> int:
    url = normalize_site_url(args.url)
    print(f"site {create_site(url, args.name, args.host or [])}")
    return 0


def add_watch(args: argparse.Namespace) -> int:
    _site(args.site)
    criteria = Criteria()
    if args.criteria is not None:
        path = Path(args.criteria)
        try:
            content = path.read_bytes()
        except OSError as exc:
            raise ValueError(f"cannot read {path}: {exc.strerror}") from exc
        if len(content) > _CRITERIA_MAX_BYTES:
            raise ValueError(f"criteria file is larger than {_CRITERIA_MAX_BYTES:,} bytes")
        criteria = Criteria.model_validate(json.loads(content))
    print(f"watch {create_watch(args.site, args.owner, criteria)}")
    return 0


def load_recipe(args: argparse.Namespace) -> int:
    _site(args.site)
    path = Path(args.file)
    try:
        recipe = load_recipe_file(path)
    except OSError as exc:
        raise ValueError(f"cannot read {path}: {exc.strerror}") from exc
    row = save_recipe(args.site, recipe, RecipeOrigin.HAND)
    print(f"recipe version {row['version']} (proposed)")
    return 0


def sample(args: argparse.Namespace) -> int:
    _recipe(args.site, args.version)
    _need_contact()
    with _site_locked(args.site):
        result = sample_recipe(args.site, args.version)
    for key, value in result["summary"].items():
        if key == "problems":
            continue
        print(f"{key}: {_line(value)}")
    for problem in result["summary"]["problems"]:
        print(f"problem: {_line(problem)}")
    print(f"titles ({len(result['jobs'])}):")
    for job in result["jobs"]:
        print(f"  {_line(job.get('title', ''))}")
    return 0


def show_sample(args: argparse.Namespace) -> int:
    row = _recipe(args.site, args.version)
    if row["sample"] is None:
        raise ValueError("this version has no sample yet")
    print(_json(row["sample"]))
    return 0


def approve(args: argparse.Namespace) -> int:
    row = _recipe(args.site, args.version)
    # Approval needs a stored sample (SDD 12.9), as in the API. decide_recipe does not check it.
    if row["sample"] is None:
        raise ValueError("the sample is not ready yet; run `sample` first")
    if failed_checks(row):
        raise ValueError("this recipe failed its checks")
    decided = decide_recipe(args.site, args.version, True, args.owner)
    print(f"recipe version {decided['version']} is active")
    return 0


def reject(args: argparse.Namespace) -> int:
    _recipe(args.site, args.version)
    decided = decide_recipe(args.site, args.version, False, args.owner)
    print(f"recipe version {decided['version']} is rejected")
    return 0


def rollback(args: argparse.Namespace) -> int:
    _recipe(args.site, args.version)
    restored = rollback_recipe(args.site, args.version, args.owner)
    print(f"recipe version {restored['version']} is active")
    return 0


def collect(args: argparse.Namespace) -> int:
    _site(args.site)
    _need_contact()
    with _site_locked(args.site):
        run_id = collect_site(args.site)
    run = get_run(run_id)
    print(
        f"run {run['id']}: {run['outcome']}, reason={run['reason']}, seen={run['seen_count']}"
        f" site_count={run['site_count']} new={run['new_count']} changed={run['changed_count']}"
        f" closed={run['closed_count']} incomplete={run['incomplete_count']}"
        f" pages={run['pages']} requests={run['requests']} bytes={run['bytes']}"
    )
    return 0


def assess(args: argparse.Namespace) -> int:
    _site(args.site)
    _need_contact()
    with _site_locked(args.site):
        result = run_assessment(args.site)
    if not result["supported"]:
        print(f"unsupported: {_line(result['reason'])}")
    elif result["recipe_version"] is None:
        print("supported; no recipe without AI. AI set-up can be started with `setup`.")
    else:
        print(f"supported; recipe version {result['recipe_version']} (proposed, {result['method']})")
    return 0


def setup(args: argparse.Namespace) -> int:
    """Start an AI set-up and run it now, in this terminal. This makes paid AI calls."""
    _site(args.site)
    _need_contact()
    with _site_locked(args.site):
        attempt_id, task_id = start_setup(args.site, args.owner, args.max_cost, args.hint)
        result: dict | None = None
        try:
            result = run_setup(attempt_id)
        finally:
            # The queued task is this run: it is closed here, so the worker does not run it again.
            if result is None:
                fail(task_id, "the set-up ended with an error; see the attempt report")
        complete(task_id, result)
    print(f"attempt {attempt_id}: {result['state']}, spent {attempt_spent(attempt_id)} USD")
    if result["recipe_version"] is not None:
        print(f"recipe version {result['recipe_version']} (proposed, ai)")
    return 0


def repair(args: argparse.Namespace) -> int:
    """Start a repair and run it now, in this terminal. This may make paid AI calls."""
    _site(args.site)
    _need_contact()
    with _site_locked(args.site):
        attempt_id, task_id = start_repair(args.site, args.owner, args.max_cost, args.hint)
        result: dict | None = None
        try:
            result = run_repair(attempt_id)
        finally:
            # The queued task is this run: it is closed here, so the worker does not run it again.
            if result is None:
                fail(task_id, "the repair ended with an error; see the attempt report")
        complete(task_id, result)
    print(f"attempt {attempt_id}: {result['state']}, spent {attempt_spent(attempt_id)} USD")
    if result["recipe_version"] is not None:
        print(
            f"recipe version {result['recipe_version']} (proposed, {result['method']});"
            " the old version stays active until this one is approved"
        )
    return 0


def switch_site(args: argparse.Namespace) -> int:
    _site(args.site)
    stopped = args.command == "stop"
    set_site_stopped(args.site, stopped)
    print(f"site {args.site} stopped={str(stopped).lower()}")
    return 0


def switch_all(args: argparse.Namespace) -> int:
    stopped = args.command == "stop-all"
    set_stop_all(stopped)
    print(f"stop_all={str(stopped).lower()}")
    return 0


def pull_vacancies(args: argparse.Namespace) -> int:
    result = pull(args.watch, args.owner, args.cursor, args.limit)
    if result is None:
        raise NotFound
    print(_json(result.model_dump(mode="json")))
    return 0


def save_page(args: argparse.Namespace) -> int:
    out = Path(args.out).resolve()
    if not out.is_relative_to(RECORDED_DIR.resolve()):
        raise ValueError(f"--out must be inside {RECORDED_DIR}")
    _need_contact()
    site = _site(args.site)
    budget = RunBudget(_SAVE_PAGE_LIMITS)
    fetcher = LiveFetcher(args.site, site["allowed_hosts"], budget)
    try:
        page = fetcher.get(args.url)
    except FetchError as exc:
        raise ValueError(f"fetch failed: {exc.reason.value} ({exc})") from exc
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page.text, encoding="utf-8")
    print(f"status {page.status}, {_line(page.content_type)}, {page.bytes_read} bytes")
    return 0


def replay(args: argparse.Namespace) -> int:
    """Replay live recipes against their recorded pages (RCP-7). Exit code 1 when any differs."""
    if args.site is None:
        results = replay_all()
    else:
        _site(args.site)
        row = get_active_recipe(args.site)
        if row is None:
            raise ValueError("this site has no live recipe")
        results = [replay_recipe(row)]
    if not results:
        print("no live recipe to replay")
    for result in results:
        head = f"site {result['site_id']} version {result['version']}"
        if result["ok"]:
            print(f"{head}: ok, {result['jobs']} jobs")
        else:
            print(f"{head}: DIFFERS, {result['jobs']} jobs: {_line('; '.join(result['differences']))}")
    return 0 if all(result["ok"] for result in results) else 1


def run_worker(args: argparse.Namespace) -> int:
    worker.main()
    return 0


def export_openapi(args: argparse.Namespace) -> int:
    """Write the service interface to a file, the copy that Job Engine builds against (SDD 10.2)."""
    from src.api import app  # Only this command needs the service.

    content = json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"
    out = Path(args.out)
    try:
        out.write_text(content, encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"cannot write {out}: {exc.strerror}") from exc
    print(f"wrote {_line(out)}")
    return 0


# --- The parser. ---


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.cli", description="Operator commands for the scraper."
    )
    commands = parser.add_subparsers(dest="command", title="commands", metavar="<command>")

    Handler = Callable[[argparse.Namespace], int]

    def command(name: str, handler: Handler, text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=text, description=text)
        sub.set_defaults(handler=handler)
        return sub

    sub = command("add-site", add_site, "Register a careers site.")
    sub.add_argument("--url", required=True, help="the careers page URL")
    sub.add_argument("--name", required=True, help="the company name")
    sub.add_argument("--host", action="append", help="another allowed host (may repeat)")

    sub = command("add-watch", add_watch, "Add an owner's watch on a site.")
    sub.add_argument("--site", type=int, required=True)
    sub.add_argument("--owner", required=True, help="the opaque owner id")
    sub.add_argument("--criteria", help="a JSON file with the shared criteria")

    sub = command("load-recipe", load_recipe, "Load a hand-written recipe file as a proposed version.")
    sub.add_argument("--site", type=int, required=True)
    sub.add_argument("--file", required=True, help="the recipe, as YAML")

    for name, handler, text in (
        ("sample", sample, "Run a sample of a proposed version now (fetches live pages)."),
        ("show-sample", show_sample, "Print the stored sample of a version."),
    ):
        sub = command(name, handler, text)
        sub.add_argument("--site", type=int, required=True)
        sub.add_argument("--version", type=int, required=True)

    for name, handler, text in (
        ("approve", approve, "Approve a sampled version; it becomes active."),
        ("reject", reject, "Reject a proposed version."),
        ("rollback", rollback, "Make a version that was live before active again."),
    ):
        sub = command(name, handler, text)
        sub.add_argument("--site", type=int, required=True)
        sub.add_argument("--version", type=int, required=True)
        sub.add_argument("--owner", required=True, help="the opaque owner id who decides")

    sub = command("collect", collect, "Collect one site now (fetches live pages).")
    sub.add_argument("--site", type=int, required=True)

    sub = command("assess", assess, "Assess a site now, then try plain analysis; no AI (fetches live pages).")
    sub.add_argument("--site", type=int, required=True)

    sub = command(
        "setup",
        setup,
        "Start an AI set-up for a registered site and run it now. This makes PAID AI calls, up to"
        " --max-cost USD (fetches live pages).",
    )
    sub.add_argument("--site", type=int, required=True)
    sub.add_argument("--owner", required=True, help="the opaque owner id who agreed to the cost")
    sub.add_argument(
        "--max-cost", type=_usd, required=True, help="the most the paid AI calls may cost, in USD"
    )
    sub.add_argument("--hint", help="a short hint for the AI, at most 500 characters are kept")

    sub = command(
        "repair",
        repair,
        "Repair the recipe of a site with a live recipe and run it now: plain analysis first, then"
        " the AI. This makes PAID AI calls, up to --max-cost USD (fetches live pages). The old recipe"
        " stays active until the new one is approved.",
    )
    sub.add_argument("--site", type=int, required=True)
    sub.add_argument("--owner", required=True, help="the opaque owner id who agreed to the cost")
    sub.add_argument(
        "--max-cost", type=_usd, required=True, help="the most the paid AI calls may cost, in USD"
    )
    sub.add_argument("--hint", help="a short hint for the AI, at most 500 characters are kept")

    for name, text in (
        ("stop", "Stop one site. A running collection stops at its next page."),
        ("resume", "Lift one site's stop."),
    ):
        command(name, switch_site, text).add_argument("--site", type=int, required=True)
    command("stop-all", switch_all, "Stop all collection.")
    command("resume-all", switch_all, "Lift the service-wide stop.")

    sub = command("pull", pull_vacancies, "Print a watch's vacancies after a cursor.")
    sub.add_argument("--watch", type=int, required=True)
    sub.add_argument("--owner", required=True)
    sub.add_argument("--cursor", type=int, default=0)
    sub.add_argument("--limit", type=int, default=200)

    sub = command("save-page", save_page, "Fetch one live page and save it under data/recorded/.")
    sub.add_argument("--site", type=int, required=True)
    sub.add_argument("--url", required=True)
    sub.add_argument("--out", required=True, help="a file path inside data/recorded/")

    sub = command(
        "replay",
        replay,
        "Replay every live recipe against its recorded pages and compare with its sample (no network).",
    )
    sub.add_argument("--site", type=int, help="only this site's live recipe")

    command("run-worker", run_worker, "Run the worker in this terminal until Ctrl-C.")

    sub = command("export-openapi", export_openapi, "Write the service interface as an OpenAPI file.")
    sub.add_argument("--out", default=str(PROJECT_ROOT / "docs" / "openapi.json"), help="the file to write")
    return parser


def _usd(text: str) -> Decimal:
    try:
        amount = Decimal(text)
    except InvalidOperation:
        raise argparse.ArgumentTypeError("must be an amount in USD, such as 0.20") from None
    if not amount.is_finite():
        raise argparse.ArgumentTypeError("must be an amount in USD, such as 0.20")
    return amount


def _error_lines(exc: ValueError) -> list[str]:
    if isinstance(exc, ValidationError):
        # Only where and what: the rejected input itself is not echoed.
        return [
            f"{'.'.join(str(part) for part in problem['loc']) or 'input'}: {problem['msg']}"
            for problem in exc.errors()
        ]
    return [str(exc)]


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 2
    if args.command != "export-openapi":  # It reads the code only, so it needs no database.
        migrate()
    try:
        return args.handler(args)
    except NotFound:
        print("error: not found", file=sys.stderr)
        return 1
    except ValueError as exc:
        for line in _error_lines(exc):
            print(f"error: {_line(scrub(line))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
