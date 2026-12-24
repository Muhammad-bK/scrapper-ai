"""robots.txt rules and cache (T-104, SDD 6.5, POL-1)."""

import ast
import time
from pathlib import Path

import pytest

from src.db import connection
from src.robots import ROBOTS_AGENT, allowed, load_cached, robots_url, save_cached

SITE = "https://a.example"


def test_robots_url() -> None:
    assert robots_url("https", "a.example") == "https://a.example/robots.txt"
    assert robots_url("http", "b.example:8080") == "http://b.example:8080/robots.txt"


def test_agent_name() -> None:
    assert ROBOTS_AGENT == "JobScraper"


# --- allowed: the cases the ticket names -------------------------------------------------------------


def test_disallowed_path_for_everyone() -> None:
    body = "User-agent: *\nDisallow: /private/"
    assert allowed(200, body, f"{SITE}/jobs") is True
    assert allowed(200, body, f"{SITE}/private/x") is False


def test_rule_for_our_agent_beats_star() -> None:
    body = "User-agent: *\nAllow: /\n\nUser-agent: JobScraper\nDisallow: /\n"
    assert allowed(200, body, f"{SITE}/") is False
    assert allowed(200, body, f"{SITE}/jobs") is False
    assert allowed(200, body, f"{SITE}/jobs/1?x=y") is False


def test_empty_body_allows_everything() -> None:
    assert allowed(200, "", f"{SITE}/jobs") is True


@pytest.mark.parametrize(
    ("status", "expected"),
    [(404, True), (410, True), (401, False), (403, False), (500, False), (None, False)],
)
def test_status_without_rules(status: int | None, expected: bool) -> None:
    body = "User-agent: *\nAllow: /\n"
    assert allowed(status, body, f"{SITE}/jobs") is expected


@pytest.mark.parametrize("status", [0, 100, 201, 204, 206, 301, 302, 304, 400, 429, 502, 503, 999])
def test_any_other_status_disallows(status: int) -> None:
    assert allowed(status, "", f"{SITE}/jobs") is False


# --- allowed: conservative readings where urllib.robotparser alone would let a URL through -----------


def test_agent_name_is_case_insensitive() -> None:
    body = "User-agent: jobscraper\nDisallow: /\n"
    assert allowed(200, body, f"{SITE}/jobs") is False
    body = "User-agent: JOBSCRAPER/2.0\nDisallow: /\n"
    assert allowed(200, body, f"{SITE}/jobs") is False


def test_other_agents_rules_do_not_apply() -> None:
    body = "User-agent: OtherBot\nDisallow: /\n"
    assert allowed(200, body, f"{SITE}/jobs") is True


def test_wildcard_in_path() -> None:
    body = "User-agent: *\nDisallow: /*/apply\nDisallow: /*.pdf$\n"
    assert allowed(200, body, f"{SITE}/jobs/42/apply") is False
    assert allowed(200, body, f"{SITE}/files/list.pdf") is False
    assert allowed(200, body, f"{SITE}/files/list.pdf?v=1") is True
    assert allowed(200, body, f"{SITE}/jobs/42") is True


def test_dollar_anchor() -> None:
    body = "User-agent: *\nDisallow: /jobs$\n"
    assert allowed(200, body, f"{SITE}/jobs") is False
    assert allowed(200, body, f"{SITE}/jobs/1") is True


def test_query_string_rules() -> None:
    body = "User-agent: *\nDisallow: /*?sort=\n"
    assert allowed(200, body, f"{SITE}/jobs?sort=date") is False
    assert allowed(200, body, f"{SITE}/jobs?page=2") is True


def test_longest_rule_wins_whatever_the_order() -> None:
    # robotparser alone takes the first matching line and would allow /private/x here.
    body = "User-agent: *\nAllow: /\nDisallow: /private/\n"
    assert allowed(200, body, f"{SITE}/private/x") is False
    assert allowed(200, body, f"{SITE}/jobs") is True


def test_tie_between_allow_and_disallow_disallows() -> None:
    body = "User-agent: *\nAllow: /jobs\nDisallow: /jobs\n"
    assert allowed(200, body, f"{SITE}/jobs") is False


def test_more_specific_allow_still_needs_robotparser_to_agree() -> None:
    # RFC 9309 would allow /jobs/ here (longer Allow). robotparser takes the first line and disallows.
    # When the two readings disagree, the URL is not allowed.
    body = "User-agent: *\nDisallow: /\nAllow: /jobs/\n"
    assert allowed(200, body, f"{SITE}/jobs/1") is False


def test_allow_listed_first_and_longer_is_allowed() -> None:
    body = "User-agent: *\nAllow: /jobs/\nDisallow: /\n"
    assert allowed(200, body, f"{SITE}/jobs/1") is True
    assert allowed(200, body, f"{SITE}/about") is False


def test_split_groups_for_star_are_merged() -> None:
    # robotparser alone keeps only the first `*` group and would allow /b.
    body = "User-agent: *\nDisallow: /a\n\nUser-agent: *\nDisallow: /b\n"
    assert allowed(200, body, f"{SITE}/a") is False
    assert allowed(200, body, f"{SITE}/b") is False


def test_split_groups_for_our_agent_are_merged() -> None:
    body = "User-agent: JobScraper\nDisallow: /a\n\nUser-agent: JobScraper\nDisallow: /b\n"
    assert allowed(200, body, f"{SITE}/b") is False


def test_blank_line_between_agent_and_rules() -> None:
    # robotparser alone drops the agent at the blank line and would allow everything.
    body = "User-agent: JobScraper\n\nDisallow: /\n"
    assert allowed(200, body, f"{SITE}/jobs") is False


def test_shared_group_of_several_agents() -> None:
    body = "User-agent: OtherBot\nUser-agent: JobScraper\nDisallow: /\n"
    assert allowed(200, body, f"{SITE}/jobs") is False


def test_byte_order_mark_does_not_hide_rules() -> None:
    body = "\ufeffUser-agent: *\nDisallow: /\n"
    assert allowed(200, body, f"{SITE}/jobs") is False


def test_comments_and_windows_line_ends() -> None:
    body = "# hello\r\nUser-agent: * # everyone\r\nDisallow: /private/ # keep out\r\n"
    assert allowed(200, body, f"{SITE}/private/x") is False
    assert allowed(200, body, f"{SITE}/jobs") is True


def test_percent_encoding_is_compared_decoded() -> None:
    body = "User-agent: *\nDisallow: /caf%C3%A9/\n"
    assert allowed(200, body, f"{SITE}/café/1") is False
    body = "User-agent: *\nDisallow: /café/\n"
    assert allowed(200, body, f"{SITE}/caf%C3%A9/1") is False


def test_empty_disallow_allows() -> None:
    body = "User-agent: *\nDisallow:\n"
    assert allowed(200, body, f"{SITE}/jobs") is True


def test_rules_before_any_agent_are_ignored() -> None:
    body = "Disallow: /jobs\nUser-agent: *\nDisallow: /private/\n"
    assert allowed(200, body, f"{SITE}/jobs") is True
    assert allowed(200, body, f"{SITE}/private/") is False


def test_hostile_pattern_does_not_hang() -> None:
    pattern = "/" + "*a" * 40 + "b"
    body = f"User-agent: *\nDisallow: {pattern}\n"
    url = f"{SITE}/" + "a" * 5000
    started = time.monotonic()
    assert allowed(200, body, url) is True
    assert time.monotonic() - started < 2


def test_module_imports_no_http_library() -> None:
    path = Path(__file__).resolve().parent.parent / "src" / "robots.py"
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
    for banned in ("httpx", "requests", "urllib.request", "socket", "http", "urllib3", "aiohttp"):
        assert not any(name == banned or name.startswith(banned + ".") for name in names), banned


# --- cache ------------------------------------------------------------------------------------------


def test_unknown_host_is_not_cached(db: str) -> None:
    assert load_cached("unknown.example") is None


def test_saved_row_is_loaded(db: str) -> None:
    save_cached("a.example", 200, "x")
    row = load_cached("a.example")
    assert row is not None
    assert row["host"] == "a.example"
    assert row["status"] == 200
    assert row["body"] == "x"
    assert row["fetched_at"] is not None


def test_zero_max_age_returns_nothing(db: str) -> None:
    save_cached("a.example", 200, "x")
    assert load_cached("a.example", max_age_seconds=0) is None


def test_old_row_is_not_returned(db: str) -> None:
    save_cached("a.example", 200, "x")
    with connection() as conn:
        conn.execute(
            "UPDATE robots_cache SET fetched_at = now() - interval '86401 seconds' WHERE host = 'a.example'"
        )
    assert load_cached("a.example") is None
    assert load_cached("a.example", max_age_seconds=90000) is not None


def test_future_row_is_not_returned(db: str) -> None:
    save_cached("a.example", 200, "x")
    with connection() as conn:
        conn.execute(
            "UPDATE robots_cache SET fetched_at = now() + interval '1 hour' WHERE host = 'a.example'"
        )
    assert load_cached("a.example") is None


def test_second_save_replaces_first(db: str) -> None:
    save_cached("a.example", 200, "x")
    save_cached("a.example", 404, "y")
    row = load_cached("a.example")
    assert row is not None
    assert row["status"] == 404
    assert row["body"] == "y"
    with connection() as conn:
        count = conn.execute("SELECT count(*) AS n FROM robots_cache WHERE host = 'a.example'").fetchone()
    assert count["n"] == 1


def test_hosts_are_kept_apart(db: str) -> None:
    save_cached("a.example", 200, "x")
    save_cached("b.example", 403, "")
    assert load_cached("a.example")["status"] == 200
    assert load_cached("b.example")["status"] == 403


def test_body_is_cut_at_500000_characters(db: str) -> None:
    save_cached("a.example", 200, "y" * 500_010)
    row = load_cached("a.example")
    assert row is not None
    assert len(row["body"]) == 500_000
