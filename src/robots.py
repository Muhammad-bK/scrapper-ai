"""robots.txt rules and the 24-hour robots.txt cache (SDD 6.5, POL-1).

This module fetches nothing. The fetcher (T-107) gets robots.txt and passes the answer in.

`allowed` is conservative: a URL is allowed only when Python's own `urllib.robotparser` allows it **and**
a strict second reading allows it too. The second reading covers what `robotparser` misses and would
otherwise let through: `*` and `$` in paths, the longest matching rule winning (RFC 9309), groups for
the same agent split across the file, and a blank line between `User-agent` and its rules. When the
two readings disagree, the URL is not allowed.
"""

from urllib.parse import unquote, urlsplit
from urllib.robotparser import RobotFileParser

from src.db import connection

ROBOTS_AGENT = "JobScraper"
ROBOTS_BODY_LIMIT = 500_000

_Rule = tuple[bool, str]  # (is an Allow rule, path pattern)


def robots_url(scheme: str, host: str) -> str:
    """The robots.txt address for a host."""
    return f"{scheme}://{host}/robots.txt"


def allowed(status: int | None, body: str, url: str) -> bool:
    """Whether robots.txt lets the scraper fetch `url`.

    `status` is the status of the robots.txt response, or `None` when it could not be fetched.
    """
    if status in (404, 410):
        return True
    if status != 200:
        # 401, 403, any other status, a timeout: nothing is allowed.
        return False
    lines = body.removeprefix("\ufeff").splitlines()
    parser = RobotFileParser()
    parser.parse(lines)
    return parser.can_fetch(ROBOTS_AGENT, url) and _strict_allowed(lines, url)


def _groups(lines: list[str]) -> list[tuple[list[str], list[_Rule]]]:
    """Split robots.txt into groups of (user agents, rules). Blank lines do not end a group."""
    groups: list[tuple[list[str], list[_Rule]]] = []
    for raw in lines:
        line = raw.split("#", 1)[0].strip()
        key, colon, value = line.partition(":")
        if not colon:
            continue
        key = key.strip().lower()
        value = value.strip()
        if key == "user-agent":
            if not groups or groups[-1][1]:
                groups.append(([], []))
            groups[-1][0].append(value.split("/", 1)[0].strip().lower())
        elif key in ("allow", "disallow") and groups:
            groups[-1][1].append((key == "allow", value))
    return groups


def _rules_for_us(lines: list[str]) -> list[_Rule]:
    """The rules of every group naming our agent, or else of every `*` group."""
    groups = _groups(lines)
    ours = [rule for agents, rules in groups if ROBOTS_AGENT.lower() in agents for rule in rules]
    if ours:
        return ours
    return [rule for agents, rules in groups if "*" in agents for rule in rules]


def _matches(pattern: str, path: str) -> bool:
    """Whether a robots.txt path pattern matches `path` from its start.

    `*` matches any run of characters. A final `$` anchors the end. The loop never backtracks further
    than the last `*`, so a hostile pattern cannot make it hang.
    """
    if pattern.endswith("$"):
        pattern = pattern[:-1]
    else:
        pattern += "*"
    p = s = 0
    star = -1
    mark = 0
    while s < len(path):
        if p < len(pattern) and pattern[p] == "*":
            star, mark = p, s
            p += 1
        elif p < len(pattern) and pattern[p] == path[s]:
            p += 1
            s += 1
        elif star != -1:
            p = star + 1
            mark += 1
            s = mark
        else:
            return False
    while p < len(pattern) and pattern[p] == "*":
        p += 1
    return p == len(pattern)


def _strict_allowed(lines: list[str], url: str) -> bool:
    """The longest matching rule wins. On a tie, Disallow wins."""
    parts = urlsplit(url)
    path = unquote(parts.path or "/")
    if parts.query:
        path += "?" + unquote(parts.query)
    longest_allow = -1
    longest_disallow = -1
    for is_allow, pattern in _rules_for_us(lines):
        pattern = unquote(pattern)
        if not pattern or not _matches(pattern, path):
            continue
        if is_allow:
            longest_allow = max(longest_allow, len(pattern))
        else:
            longest_disallow = max(longest_disallow, len(pattern))
    return longest_disallow < 0 or longest_allow > longest_disallow


def load_cached(host: str, max_age_seconds: int = 86400) -> dict | None:
    """The `robots_cache` row for `host`, or `None` if there is none or it is too old."""
    with connection() as conn:
        return conn.execute(
            "SELECT host, fetched_at, status, body FROM robots_cache"
            " WHERE host = %s AND fetched_at <= now() AND now() - fetched_at < %s * interval '1 second'",
            (host, max_age_seconds),
        ).fetchone()


def save_cached(host: str, status: int, body: str) -> None:
    """Insert or replace the `robots_cache` row for `host`, keeping the first 500,000 characters of `body`."""
    with connection() as conn:
        conn.execute(
            "INSERT INTO robots_cache (host, fetched_at, status, body) VALUES (%s, now(), %s, %s)"
            " ON CONFLICT (host) DO UPDATE"
            " SET fetched_at = EXCLUDED.fetched_at, status = EXCLUDED.status, body = EXCLUDED.body",
            (host, status, body[:ROBOTS_BODY_LIMIT]),
        )
