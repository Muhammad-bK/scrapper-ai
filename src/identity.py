"""Stable vacancy keys, list fingerprints and canonical URLs (SDD 8.3, 8.4)."""

import hashlib
from collections import Counter
from urllib.parse import unquote_plus, urlsplit, urlunsplit

from src.models import KeyStrength

_TRACKING_PARAMETERS = {"gclid", "fbclid", "ref", "source", "src"}
_DEFAULT_PORT_SUFFIXES = {"http": ":80", "https": ":443"}


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_query(query: str) -> str:
    """Drop tracking parameters and sort the rest. The kept text is not re-encoded."""
    kept: list[tuple[str, str, str]] = []
    for part in query.split("&"):
        if not part:
            continue
        raw_name, _, value = part.partition("=")
        name = unquote_plus(raw_name)
        if name.startswith("utm_") or name in _TRACKING_PARAMETERS:
            continue
        kept.append((name, unquote_plus(value), part))
    return "&".join(part for _name, _value, part in sorted(kept))


def canonical_url(url: str) -> str:
    """One spelling for a URL: lower-case scheme and host, no fragment or tracking, sorted query."""
    parts = urlsplit(url)
    userinfo, at, host = parts.netloc.rpartition("@")
    # Every trailing slash goes, so that a second call changes nothing.
    path = parts.path.rstrip("/") or ("/" if parts.path else "")
    return urlunsplit((parts.scheme, userinfo + at + host.lower(), path, _canonical_query(parts.query), ""))


def normalize_site_url(url: str) -> str:
    """The canonical URL of a site, also without a default port."""
    parts = urlsplit(canonical_url(url))
    suffix = _DEFAULT_PORT_SUFFIXES.get(parts.scheme)
    netloc = parts.netloc.removesuffix(suffix) if suffix else parts.netloc
    return urlunsplit(parts._replace(netloc=netloc))


def list_fingerprint(fields: dict[str, str]) -> str:
    """A digest of a job's list-level fields. A new value means the detail page is read again."""
    return _sha256("\n".join(f"{name}={value}" for name, value in sorted(fields.items())))


def assign_keys(jobs: list[dict[str, str]]) -> list[tuple[str, KeyStrength]]:
    """One (key, strength) per job of a run, in order. Keys within the list are all different."""
    urls = [canonical_url(job["url"]) for job in jobs]
    url_counts = Counter(urls)
    used: set[str] = set()
    keys: list[tuple[str, KeyStrength]] = []
    for job, url in zip(jobs, urls, strict=True):
        if job.get("posting_id"):
            key, strength = f"id:{job['posting_id']}", KeyStrength.STRONG
        elif url_counts[url] == 1:
            key, strength = f"url:{url}", KeyStrength.MEDIUM
        else:
            digest = _sha256(f"{job['title']}\n{job.get('location', '')}\n{url}")
            key, strength = f"weak:{digest[:32]}", KeyStrength.WEAK
        unique, number = key, 1
        while unique in used:
            number += 1
            unique = f"{key}#{number}"
        used.add(unique)
        keys.append((unique, strength))
    return keys
