"""The loose filter (SDD 9.2). When in doubt, a vacancy matches: Job Engine stays the judge."""

import re
import unicodedata

from src.models import Criteria

REMOTE_WORDS = ("remote", "home office", "homeoffice", "work from home", "telecommute")


def fold(text: str) -> str:
    """Lower case without accents, so "München" and "munchen" compare equal."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char)).replace("ß", "ss")


def contains_keyword(text: str, keyword: str) -> bool:
    """True when the keyword appears in the text as whole words."""
    wanted = fold(keyword)
    if not wanted:
        return False
    # [^\W_] is "a letter or a digit"
    return re.search(rf"(?<![^\W_]){re.escape(wanted)}(?![^\W_])", fold(text)) is not None


def _any_in(keywords: list[str] | tuple[str, ...], text: str) -> bool:
    return any(contains_keyword(text, keyword) for keyword in keywords)


def _spaced(text: str) -> str:
    """Punctuation and underscores become spaces, so "PART_TIME" and "part-time" compare equal."""
    return re.sub(r"[\W_]+", " ", fold(text)).strip()


def title_could_match(criteria: Criteria, title: str) -> bool:
    """The role and excluded-title checks, looking at the title only."""
    if _any_in(criteria.excluded_title_keywords, title):
        return False
    return not criteria.role_keywords or _any_in(criteria.role_keywords, title)


def _role_matches(criteria: Criteria, title: str, description: str | None) -> bool:
    keywords = criteria.role_keywords
    return not keywords or _any_in(keywords, title) or _any_in(keywords, description or "")


def _location_matches(criteria: Criteria, location: str | None, work_arrangement: str | None) -> bool:
    if not criteria.locations or not (location or "").strip():
        return True
    if _any_in(criteria.locations, location):
        return True
    return bool(criteria.remote) and (
        _any_in(REMOTE_WORDS, location) or _any_in(REMOTE_WORDS, work_arrangement or "")
    )


def _employment_type_matches(criteria: Criteria, employment_type: str | None) -> bool:
    if not criteria.employment_types or not (employment_type or "").strip():
        return True
    return any(
        contains_keyword(_spaced(employment_type), _spaced(wanted)) for wanted in criteria.employment_types
    )


def first_failed_check(
    criteria: Criteria,
    title: str,
    description: str | None,
    location: str | None,
    employment_type: str | None,
    work_arrangement: str | None,
) -> str | None:
    """The first check of SDD 9.2 that fails, or None when the vacancy matches."""
    if not _role_matches(criteria, title, description):
        return "role"
    if _any_in(criteria.excluded_title_keywords, title):
        return "excluded_title"
    if not _location_matches(criteria, location, work_arrangement):
        return "location"
    if not _employment_type_matches(criteria, employment_type):
        return "employment_type"
    return None


def matches(
    criteria: Criteria,
    title: str,
    description: str | None,
    location: str | None,
    employment_type: str | None,
    work_arrangement: str | None,
) -> bool:
    """True when the role, excluded-title, location and employment-type checks all pass."""
    failed = first_failed_check(criteria, title, description, location, employment_type, work_arrangement)
    return failed is None
