import pytest

from src.matching import REMOTE_WORDS, contains_keyword, fold, matches, title_could_match
from src.models import Criteria


def check(
    criteria: Criteria,
    title: str = "Python Developer",
    description: str | None = None,
    location: str | None = None,
    employment_type: str | None = None,
    work_arrangement: str | None = None,
) -> bool:
    return matches(criteria, title, description, location, employment_type, work_arrangement)


def test_fold_removes_case_and_accents() -> None:
    assert fold("München Straße") == "munchen strasse"


@pytest.mark.parametrize(
    ("text", "keyword", "expected"),
    [
        ("Senior Java Developer", "java", True),
        ("JavaScript Developer", "java", False),
        ("C++ Engineer", "c++", True),
        ("Werkstudent (m/w/d)", "werkstudent", True),
        ("anything", "", False),
        ("Office in München", "munchen", True),
        ("java_developer", "java", True),
        ("Java8 Developer", "java", False),
        ("C Engineer", "c++", False),
        ("Node Developer", "n.de", False),
    ],
)
def test_contains_keyword(text: str, keyword: str, expected: bool) -> None:
    assert contains_keyword(text, keyword) is expected


def test_empty_criteria_match_everything() -> None:
    assert check(Criteria(), "Anything", "text", "Anywhere", "Full-time", "onsite")
    assert check(Criteria(), "Anything")


@pytest.mark.parametrize(
    ("title", "description", "expected"),
    [
        ("Python Developer", None, True),
        ("Developer", "We use Python daily.", True),
        ("Developer", "We use Go daily.", False),
        ("Developer", None, False),
    ],
)
def test_role_keyword(title: str, description: str | None, expected: bool) -> None:
    assert check(Criteria(role_keywords=["python"]), title, description) is expected


def test_excluded_word_in_title_wins_over_role_keyword() -> None:
    criteria = Criteria(role_keywords=["python"], excluded_title_keywords=["intern"])
    assert not check(criteria, "Python Intern")


def test_excluded_word_only_in_description_is_ignored() -> None:
    criteria = Criteria(excluded_title_keywords=["intern"])
    assert check(criteria, "Python Developer", "You will mentor an intern.")


@pytest.mark.parametrize(
    ("location", "expected"),
    [("Munich, Germany", True), ("Berlin", False), (None, True), ("", True), ("  ", True)],
)
def test_location(location: str | None, expected: bool) -> None:
    assert check(Criteria(locations=["Munich"]), location=location) is expected


@pytest.mark.parametrize(("remote", "expected"), [(True, True), (False, False), (None, False)])
def test_remote_location(remote: bool | None, expected: bool) -> None:
    criteria = Criteria(locations=["Munich"], remote=remote)
    assert check(criteria, location="Remote (EU)") is expected


@pytest.mark.parametrize("word", REMOTE_WORDS)
def test_every_remote_word_counts(word: str) -> None:
    criteria = Criteria(locations=["Munich"], remote=True)
    assert check(criteria, location=f"Berlin / {word.title()}")


def test_remote_work_arrangement() -> None:
    criteria = Criteria(locations=["Munich"], remote=True)
    assert check(criteria, location="Berlin", work_arrangement="TELECOMMUTE")


@pytest.mark.parametrize(
    ("employment_type", "expected"),
    [
        ("Part-time, temporary", True),
        ("Full-time", False),
        (None, True),
        ("", True),
        ("PART_TIME", True),
        ("FULL_TIME, PART_TIME", True),
        ("FULL_TIME", False),
        ("Part time", True),
    ],
)
def test_employment_type(employment_type: str | None, expected: bool) -> None:
    criteria = Criteria(employment_types=["part-time"])
    assert check(criteria, employment_type=employment_type) is expected


def test_all_checks_must_pass() -> None:
    criteria = Criteria(role_keywords=["python"], locations=["Munich"], employment_types=["part-time"])
    assert check(criteria, location="Munich", employment_type="Part-time")
    assert not check(criteria, location="Berlin", employment_type="Part-time")


def test_seniority_and_languages_are_not_filtered() -> None:
    criteria = Criteria(seniority=["senior"], languages=["German"])
    assert check(criteria, "Junior Developer", "English only")


def test_title_could_match_with_role_keyword() -> None:
    criteria = Criteria(role_keywords=["python"])
    assert title_could_match(criteria, "Python Developer")
    assert not title_could_match(criteria, "Office Manager")


def test_title_could_match_without_role_keywords() -> None:
    criteria = Criteria(excluded_title_keywords=["intern"], locations=["Munich"])
    assert title_could_match(criteria, "Office Manager")
    assert not title_could_match(criteria, "Marketing Intern")
