"""A collection run over the hand-written fixture sites (ticket T-207, SDD 8.1, 8.5)."""

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.collect import collect_site, needs_detail, qualifies
from src.config import reset_settings_cache
from src.db import connection
from src.fetch import RecordedFetcher
from src.models import Criteria, Limits, Recipe, RecipeOrigin
from src.recipes import decide_recipe, save_recipe
from src.runs import get_run
from src.sites import create_site, create_watch
from tests.fixture_sites import FIXTURES, fixture_fetcher, fixture_recipe

HOST = "careers.example.test"
OWNER = "owner-1"
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
LIST_URLS = [f"https://{HOST}/jobs?page={n}" for n in (1, 2, 3)]
ROOT = Path(__file__).resolve().parent.parent


def job_url(number: int) -> str:
    return f"https://{HOST}/job/{number}"


def make_site(
    name: str = "simple_html",
    *,
    recipe: Recipe | None = None,
    approve: bool = True,
    criteria: Criteria | None = None,
) -> int:
    """Create the site, save and approve its recipe, and add one watch (empty criteria by default)."""
    recipe = recipe if recipe is not None else fixture_recipe(name)
    site_id = create_site(recipe.start_urls[0], "Example Orbit Labs", [HOST])
    row = save_recipe(site_id, recipe, RecipeOrigin.HAND)
    if approve:
        decide_recipe(site_id, row["version"], True, OWNER)
    create_watch(site_id, OWNER, criteria if criteria is not None else Criteria())
    return site_id


def fixture_pages(name: str) -> dict[str, tuple[str, str]]:
    """The fixture's pages as a dict, so a test can change some of them."""
    directory = FIXTURES / name
    entries = json.loads((directory / "pages.json").read_text(encoding="utf-8"))
    return {
        entry["url"]: (entry["content_type"], (directory / entry["file"]).read_text(encoding="utf-8"))
        for entry in entries
    }


def replace_page(pages: dict[str, tuple[str, str]], url: str, old: str, new: str) -> None:
    content_type, body = pages[url]
    assert old in body
    pages[url] = (content_type, body.replace(old, new))


def vacancies(site_id: int) -> dict[str, dict]:
    with connection() as conn:
        rows = conn.execute("SELECT * FROM vacancies WHERE site_id = %s", (site_id,)).fetchall()
    return {row["posting_id"]: row for row in rows}


def states(site_id: int) -> dict[str, str]:
    return {posting_id: row["detail_state"] for posting_id, row in vacancies(site_id).items()}


def details_requested(fetcher: RecordedFetcher) -> list[str]:
    return [url for url in fetcher.requested if "/job/" in url]


# --- simple_html ---


def test_first_run(db: str) -> None:
    site_id = make_site()
    fetcher = fixture_fetcher("simple_html")

    run = get_run(collect_site(site_id, fetcher, NOW))

    assert run["outcome"] == "results"
    assert run["reason"] == "none"
    assert run["complete"] is True
    assert run["completeness"] == "verified"
    assert run["seen_count"] == 5 and run["site_count"] == 5
    assert run["incomplete_count"] == 1
    assert run["new_count"] == 5
    assert run["kind"] == "collect"
    assert run["pages"] == 3 and run["requests"] == 8 and run["bytes"] > 0
    assert run["finished_at"] is not None
    assert states(site_id) == {
        "101": "full",
        "102": "full",
        "103": "full",
        "104": "full",
        "105": "incomplete",
    }
    rows = vacancies(site_id)
    assert all(row["present_at_setup"] for row in rows.values())
    assert all(row["first_seen"] == NOW for row in rows.values())
    assert all(row["company"] == "Example Orbit Labs" for row in rows.values())
    assert fetcher.requested == [*LIST_URLS, *(job_url(n) for n in (101, 102, 103, 104, 105))]
    with connection() as conn:
        site = conn.execute(
            "SELECT last_run_id, last_success_at FROM sites WHERE id = %s", (site_id,)
        ).fetchone()
    assert site["last_run_id"] == run["id"] and site["last_success_at"] is not None


def test_second_run_with_the_same_pages(db: str) -> None:
    site_id = make_site()
    collect_site(site_id, fixture_fetcher("simple_html"), NOW)
    before = {key: row["change_seq"] for key, row in vacancies(site_id).items()}
    fetcher = fixture_fetcher("simple_html")

    run = get_run(collect_site(site_id, fetcher, NOW + timedelta(hours=6)))

    assert run["outcome"] == "results"
    assert run["new_count"] == 0
    assert {key: row["change_seq"] for key, row in vacancies(site_id).items()} == before
    assert fetcher.requested == [*LIST_URLS, job_url(105)]


def test_new_job_between_runs(db: str) -> None:
    site_id = make_site()
    collect_site(site_id, fixture_fetcher("simple_html"), NOW)
    pages = fixture_pages("simple_html")
    replace_page(pages, LIST_URLS[0], "5 jobs", "6 jobs")
    replace_page(
        pages,
        LIST_URLS[0],
        "</tbody>",
        '<tr class="job-row"><td><a class="job-link" href="/job/106">Invented Test Role</a></td>'
        '<td class="location">Leipzig</td></tr>\n</tbody>',
    )
    pages[job_url(106)] = pages[job_url(101)]
    fetcher = RecordedFetcher(pages)

    run = get_run(collect_site(site_id, fetcher, NOW + timedelta(hours=6)))

    assert run["outcome"] == "results"
    assert run["new_count"] == 1 and run["seen_count"] == 6
    rows = vacancies(site_id)
    assert len(rows) == 6
    assert rows["106"]["present_at_setup"] is False
    assert rows["106"]["detail_state"] == "full"
    assert details_requested(fetcher) == [job_url(106), job_url(105)]


def test_changed_list_location_reads_the_job_page_again(db: str) -> None:
    site_id = make_site()
    collect_site(site_id, fixture_fetcher("simple_html"), NOW)
    pages = fixture_pages("simple_html")
    replace_page(pages, LIST_URLS[0], '<td class="location">Berlin</td>', '<td class="location">Potsdam</td>')
    fetcher = RecordedFetcher(pages)

    run = get_run(collect_site(site_id, fetcher, NOW + timedelta(hours=6)))

    assert run["outcome"] == "results"
    assert details_requested(fetcher) == [job_url(102), job_url(105)]
    assert vacancies(site_id)["102"]["location"] == "Potsdam"


# --- The size rule ---


def test_size_rule_with_a_role_keyword(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCRAPER_SIZE_LIMIT", "3")
    reset_settings_cache()
    site_id = make_site(criteria=Criteria(role_keywords=["working student"]))
    fetcher = fixture_fetcher("simple_html")

    run = get_run(collect_site(site_id, fetcher, NOW))

    assert details_requested(fetcher) == [job_url(101), job_url(103)]
    assert states(site_id) == {
        "101": "full",
        "102": "listed_only",
        "103": "full",
        "104": "listed_only",
        "105": "listed_only",
    }
    assert run["outcome"] == "results"


def test_size_rule_with_empty_criteria(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCRAPER_SIZE_LIMIT", "3")
    reset_settings_cache()
    site_id = make_site()
    fetcher = fixture_fetcher("simple_html")

    collect_site(site_id, fetcher, NOW)

    assert details_requested(fetcher) == [job_url(n) for n in (101, 102, 103, 104, 105)]


# --- Other outcomes ---


def test_empty_site(db: str) -> None:
    site_id = make_site("empty_site")

    run = get_run(collect_site(site_id, fixture_fetcher("empty_site"), NOW))

    assert run["outcome"] == "successful_empty"
    assert run["complete"] is True
    assert run["seen_count"] == 0
    assert vacancies(site_id) == {}


def test_missing_anchor_changes_no_vacancy(db: str) -> None:
    site_id = make_site()
    collect_site(site_id, fixture_fetcher("simple_html"), NOW)
    before = vacancies(site_id)
    pages = fixture_pages("simple_html")
    replace_page(pages, LIST_URLS[0], '<table id="results">', "<table>")
    fetcher = RecordedFetcher(pages)

    run = get_run(collect_site(site_id, fetcher, NOW + timedelta(hours=6)))

    assert run["outcome"] == "total_failure"
    assert run["reason"] == "structure_changed"
    assert run["complete"] is False
    assert run["detail"]
    assert vacancies(site_id) == before
    assert fetcher.requested == [LIST_URLS[0]]


def test_stopped_site_fetches_nothing(db: str) -> None:
    site_id = make_site()
    with connection() as conn:
        conn.execute("UPDATE sites SET stopped = true WHERE id = %s", (site_id,))
    fetcher = fixture_fetcher("simple_html")

    run = get_run(collect_site(site_id, fetcher, NOW))

    assert (run["outcome"], run["reason"]) == ("skipped", "kill_switch")
    assert run["recipe_id"] is not None
    assert fetcher.requested == []
    assert vacancies(site_id) == {}


def test_site_without_an_active_recipe(db: str) -> None:
    site_id = make_site(approve=False)
    fetcher = fixture_fetcher("simple_html")

    run = get_run(collect_site(site_id, fetcher, NOW))

    assert (run["outcome"], run["reason"]) == ("skipped", "none")
    assert run["recipe_id"] is None
    assert fetcher.requested == []


def test_budget_ends_during_the_detail_pass(db: str) -> None:
    recipe = fixture_recipe("simple_html").model_copy(update={"limits": Limits(max_requests=5)})
    site_id = make_site(recipe=recipe)
    fetcher = fixture_fetcher("simple_html")

    run = get_run(collect_site(site_id, fetcher, NOW))

    assert (run["outcome"], run["reason"]) == ("partial_coverage", "limit_reached")
    assert run["complete"] is True
    assert run["requests"] == 5
    assert details_requested(fetcher) == [job_url(101), job_url(102)]
    assert states(site_id) == {
        "101": "full",
        "102": "full",
        "103": "listed_only",
        "104": "listed_only",
        "105": "listed_only",
    }


def test_simple_json_without_a_detail_part(db: str) -> None:
    site_id = make_site("simple_json")
    fetcher = fixture_fetcher("simple_json")

    run = get_run(collect_site(site_id, fetcher, NOW))

    assert run["outcome"] == "results"
    assert run["new_count"] == 3
    assert states(site_id) == {"j1": "full", "j2": "full", "j3": "full"}
    assert all("/jobs?offset=" in url for url in fetcher.requested)
    assert len(fetcher.requested) == 3


def test_unknown_site(db: str) -> None:
    with pytest.raises(ValueError, match="site not found"):
        collect_site(999_999, fixture_fetcher("simple_html"), NOW)


# --- needs_detail and qualifies ---


def test_needs_detail() -> None:
    known = {
        "id:1": {"list_fingerprint": "a", "detail_state": "full"},
        "id:2": {"list_fingerprint": "a", "detail_state": "incomplete"},
        "id:3": {"list_fingerprint": "a", "detail_state": "listed_only"},
    }
    assert needs_detail("id:9", "a", known)
    assert not needs_detail("id:1", "a", known)
    assert needs_detail("id:1", "b", known)
    assert needs_detail("id:2", "a", known)
    assert needs_detail("id:3", "a", known)


def test_qualifies() -> None:
    student = [{"criteria": Criteria(role_keywords=["working student"])}]
    assert qualifies("Senior Data Engineer", 3, [], 3)
    assert not qualifies("Senior Data Engineer", 4, [], 3)
    assert not qualifies("Senior Data Engineer", 4, student, 3)
    assert qualifies("Working Student Marketing", 4, student, 3)
    assert qualifies("Senior Data Engineer", 4, [*student, {"criteria": Criteria()}], 3)
    excluded = [{"criteria": Criteria(role_keywords=["student"], excluded_title_keywords=["marketing"])}]
    assert not qualifies("Working Student Marketing", 4, excluded, 3)


# --- Rule check ---


def test_import_does_not_load_the_ai() -> None:
    code = "import sys, src.collect; print('src.llm' in sys.modules, 'google.genai' in sys.modules)"
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60, check=False
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False False"
