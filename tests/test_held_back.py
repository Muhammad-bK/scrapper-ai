"""Held-back titles: what a watch is not sent, and why (ticket T-605, SDD 15; DEL-7, DEL-4)."""

import itertools
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from src.api import app
from src.collect import collect_site
from src.config import reset_settings_cache
from src.db import connection
from src.delivery import pull
from src.matching import first_failed_check, matches
from src.models import Criteria, RecipeOrigin
from src.recipes import decide_recipe, save_recipe
from src.sites import create_site, create_watch
from src.vacancies import held_back
from tests.fixture_sites import fixture_fetcher, fixture_recipe

OWNER = "u1"
TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
JOB = ("Working Student Backend", "We build things.", "Munich", "full-time", None)


@pytest.mark.parametrize(
    ("criteria", "expected"),
    [
        (Criteria(role_keywords=["designer"]), "role"),
        (Criteria(excluded_title_keywords=["student"]), "excluded_title"),
        (Criteria(locations=["Berlin"]), "location"),
        (Criteria(employment_types=["part-time"]), "employment_type"),
        (Criteria(role_keywords=["student"], locations=["Munich"]), None),
        (Criteria(role_keywords=["designer"], locations=["Berlin"]), "role"),  # the first one wins
    ],
)
def test_first_failed_check_names_the_check(criteria: Criteria, expected: str | None) -> None:
    assert first_failed_check(criteria, *JOB) == expected


def test_matches_and_first_failed_check_never_disagree() -> None:
    criteria = [
        Criteria(),
        Criteria(role_keywords=["student"]),
        Criteria(excluded_title_keywords=["senior"], locations=["Munich"]),
        Criteria(locations=["Berlin"], remote=True),
        Criteria(employment_types=["part-time"]),
    ]
    jobs = [
        JOB,
        ("Senior Engineer", None, "Berlin", "part-time", None),
        ("Office Manager", "For a student.", "Remote", None, None),
        ("Designer", None, None, "PART_TIME", None),
        ("Working Student", None, "Hamburg", "internship", "home office"),
        ("Student", "", "", "", ""),
    ]
    combinations = list(itertools.product(criteria, jobs))
    assert len(combinations) == 30
    for wanted, job in combinations:
        assert matches(wanted, *job) is (first_failed_check(wanted, *job) is None), (wanted, job)


@pytest.fixture
def client(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", TOKEN)
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "false")
    reset_settings_cache()
    with TestClient(app) as test_client:
        yield test_client
    reset_settings_cache()


@pytest.fixture
def site_id(db: str) -> int:
    """The `simple_html` site, collected once: four full jobs and one incomplete."""
    recipe = fixture_recipe("simple_html")
    site_id = create_site(recipe.start_urls[0], "Example", [])
    save_recipe(site_id, recipe, RecipeOrigin.HAND)
    decide_recipe(site_id, 1, True, OWNER)
    collect_site(site_id, fixture_fetcher("simple_html"))
    return site_id


def _watch(site_id: int, owner_id: str = OWNER, **criteria: object) -> int:
    return create_watch(site_id, owner_id, Criteria(**criteria))


def _get(client: TestClient, watch_id: int, owner_id: str = OWNER, **params: object):
    return client.get(
        f"/v1/watches/{watch_id}/held-back", params={"owner_id": owner_id, **params}, headers=AUTH
    )


def _set(title: str, assignment: str) -> None:
    with connection() as conn:
        changed = conn.execute(f"UPDATE vacancies SET {assignment} WHERE title = %s", (title,))  # noqa: S608
        assert changed.rowcount == 1, title


def test_the_jobs_that_do_not_match_are_listed_with_the_reason(client: TestClient, site_id: int) -> None:
    response = _get(client, _watch(site_id, role_keywords=["working student"]))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 2
    assert sorted(item["title"] for item in body["items"]) == [
        "Research Assistant Machine Learning", "Senior Data Engineer",
    ]  # fmt: skip
    assert [item["reason"] for item in body["items"]] == ["role", "role"]
    assert all(set(item) == {"title", "url", "location", "first_seen", "reason"} for item in body["items"])


@pytest.mark.parametrize(
    "criteria",
    [
        {"role_keywords": ["working student"]},
        {"excluded_title_keywords": ["senior"]},
        {"locations": ["Berlin"]},
    ],
)
def test_total_is_the_pulls_held_back_count(site_id: int, criteria: dict) -> None:
    watch_id = _watch(site_id, **criteria)

    total = held_back(watch_id, OWNER)["total"]

    assert total > 0
    assert total == pull(watch_id, OWNER, 0).coverage.held_back


def test_a_job_that_was_not_fetched_says_so(site_id: int) -> None:
    _set("Senior Data Engineer", "detail_state = 'listed_only', description = NULL")
    watch_id = _watch(site_id)

    result = held_back(watch_id, OWNER)

    assert [(item["title"], item["reason"]) for item in result["items"]] == [
        ("Senior Data Engineer", "not_fetched")
    ]
    assert result["total"] == pull(watch_id, OWNER, 0).coverage.held_back


def test_a_job_whose_text_was_removed_still_adds_up(site_id: int) -> None:
    _set("Senior Data Engineer", "text_removed_at = now(), description = NULL")
    watch_id = _watch(site_id)

    result = held_back(watch_id, OWNER)

    assert [item["reason"] for item in result["items"]] == ["not_fetched"]
    assert result["total"] == pull(watch_id, OWNER, 0).coverage.held_back


def test_incomplete_and_closed_jobs_are_not_listed(site_id: int) -> None:
    watch_id = _watch(site_id, role_keywords=["astronaut"])
    assert held_back(watch_id, OWNER)["total"] == 4  # the incomplete fifth job is not one of them

    _set("Senior Data Engineer", "status = 'closed'")

    result = held_back(watch_id, OWNER)
    assert result["total"] == 3
    assert "Senior Data Engineer" not in [item["title"] for item in result["items"]]


def test_empty_criteria_hold_nothing_back(site_id: int) -> None:
    assert held_back(_watch(site_id), OWNER) == {"total": 0, "items": []}


def test_limit_and_offset_page_newest_first(client: TestClient, site_id: int) -> None:
    newest_first = (
        "Working Student Marketing", "Working Student Backend Development",
        "Research Assistant Machine Learning", "Senior Data Engineer",
    )  # fmt: skip
    for age, title in enumerate(newest_first):
        _set(title, f"last_seen = now() - interval '{age} hours'")
    watch_id = _watch(site_id, role_keywords=["astronaut"])
    everything = _get(client, watch_id).json()["items"]

    pages = [_get(client, watch_id, limit=3, offset=offset).json() for offset in (0, 3, 6)]

    assert [page["total"] for page in pages] == [4, 4, 4]
    assert pages[0]["items"] + pages[1]["items"] == everything
    assert pages[2]["items"] == []
    assert everything[0]["title"] == "Working Student Marketing"
    assert everything[-1]["title"] == "Senior Data Engineer"


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 501}, {"offset": -1}])
def test_a_bad_limit_or_offset_is_refused(client: TestClient, site_id: int, params: dict) -> None:
    assert _get(client, _watch(site_id), **params).status_code == 400


def test_another_owner_gets_404(client: TestClient, site_id: int) -> None:
    watch_id = _watch(site_id)

    theirs = _get(client, watch_id, "u2")

    assert theirs.status_code == 404
    assert theirs.json() == _get(client, watch_id + 1000, "u2").json()
    assert held_back(watch_id, "u2") is None
