"""Replay of live recipes against their recorded pages (ticket T-609, RCP-7, SDD 14). No network, no AI."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from src.cli import main
from src.db import connection
from src.models import Criteria, RecipeOrigin
from src.recipes import decide_recipe, get_active_recipe, save_recipe
from src.replay import replay_all, replay_recipe
from src.sample import sample_recipe
from src.sites import create_site, create_watch
from tests.fixture_sites import FIXTURES, fixture_fetcher, fixture_recipe

ROOT = Path(__file__).resolve().parent.parent
OWNER = "owner-1"
HOST = "careers.example.test"
FIXTURE_TITLES = [
    "Working Student Backend Development",
    "Senior Data Engineer",
    "Working Student Marketing",
    "Research Assistant Machine Learning",
    "Office Manager",
]


def _sampled_site(sample: bool = True) -> int:
    """The simple_html site with its recipe approved, after a sample when `sample` is True."""
    recipe = fixture_recipe("simple_html")
    site_id = create_site(recipe.start_urls[0], "Example Orbit Labs", [HOST])
    row = save_recipe(site_id, recipe, RecipeOrigin.HAND)
    if sample:
        sample_recipe(site_id, row["version"], fixture_fetcher("simple_html"))
    decide_recipe(site_id, row["version"], True, OWNER)
    create_watch(site_id, OWNER, Criteria())
    return site_id


def _page_text() -> list[str]:
    """Words that appear only inside the fixture pages, and markup."""
    return [*FIXTURE_TITLES, "Munich", "Example Orbit Labs", "<", "careers.example.test"]


def test_the_fixture_titles_are_the_pages_titles() -> None:
    text = (FIXTURES / "simple_html" / "list_1.html").read_text("utf-8")
    assert all(title in text for title in FIXTURE_TITLES[:3])


def test_a_sampled_recipe_replays_ok_with_five_jobs(db: str) -> None:
    site_id = _sampled_site()

    result = replay_recipe(get_active_recipe(site_id))

    assert result == {"site_id": site_id, "version": 1, "ok": True, "jobs": 5, "differences": []}


def test_a_changed_sample_title_is_one_difference_without_page_text(db: str) -> None:
    site_id = _sampled_site()
    with connection() as conn:
        conn.execute(
            "UPDATE recipes SET sample = jsonb_set(sample, '{jobs,0,title}', %s::jsonb) WHERE site_id = %s",
            (json.dumps("Invented other title"), site_id),
        )

    result = replay_recipe(get_active_recipe(site_id))

    assert result["ok"] is False and result["jobs"] == 5
    [difference] = result["differences"]
    assert "title" in difference and "position 1" in difference
    for text in [*_page_text(), "Invented other title"]:
        assert text not in difference


def test_fewer_jobs_than_the_sample_holds_is_a_difference(db: str) -> None:
    site_id = _sampled_site()
    with connection() as conn:
        # Both list pages show the same URL without their query, so drop the one stored last: page 2.
        conn.execute(
            "DELETE FROM recorded_pages WHERE id = (SELECT max(id) FROM recorded_pages WHERE role = 'list')"
        )

    result = replay_recipe(get_active_recipe(site_id))

    assert result["ok"] is False and result["jobs"] == 3
    assert result["differences"] == [
        "job at position 4 was not read (no url, no title)",
        "job at position 5 was not read (no url, no title)",
    ]


def test_a_recipe_without_recorded_pages_is_not_ok(db: str) -> None:
    site_id = _sampled_site(sample=False)

    result = replay_recipe(get_active_recipe(site_id))

    assert result == {
        "site_id": site_id, "version": 1, "ok": False, "jobs": 0, "differences": ["no recorded pages"],
    }


def test_replay_all_takes_only_active_recipes(db: str) -> None:
    site_id = _sampled_site()
    save_recipe(site_id, fixture_recipe("simple_html"), RecipeOrigin.HAND)  # version 2, proposed

    results = replay_all()

    assert [(row["site_id"], row["version"], row["ok"]) for row in results] == [(site_id, 1, True)]


def test_replay_makes_no_request_beyond_the_recorded_pages(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import src.collect
    import src.sample

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("replay tried to build a live fetcher")

    site_id = _sampled_site()
    monkeypatch.setattr(src.collect, "LiveFetcher", refuse)
    monkeypatch.setattr(src.sample, "LiveFetcher", refuse)
    assert replay_recipe(get_active_recipe(site_id))["ok"] is True


def test_the_command_returns_0_when_all_are_ok(db: str, capsys: pytest.CaptureFixture[str]) -> None:
    site_id = _sampled_site()

    assert main(["replay"]) == 0
    assert capsys.readouterr().out.splitlines() == [f"site {site_id} version 1: ok, 5 jobs"]
    assert main(["replay", "--site", str(site_id)]) == 0


def test_the_command_returns_1_when_one_differs(db: str, capsys: pytest.CaptureFixture[str]) -> None:
    good = _sampled_site()
    other = create_site("https://jobs.example.test/jobs", "Example", ["careers.example.test"])
    row = save_recipe(other, fixture_recipe("simple_html"), RecipeOrigin.HAND)
    decide_recipe(other, row["version"], True, OWNER)  # approved with no sample: no recorded pages

    assert main(["replay"]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines == [
        f"site {good} version 1: ok, 5 jobs",
        f"site {other} version 1: DIFFERS, 0 jobs: no recorded pages",
    ]
    assert main(["replay", "--site", str(good)]) == 0
    assert main(["replay", "--site", str(other)]) == 1


def test_the_command_with_no_live_recipe(db: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["replay"]) == 0
    assert capsys.readouterr().out.strip() == "no live recipe to replay"
    site_id = create_site("https://jobs.example.test/jobs", "Example", [])
    assert main(["replay", "--site", str(site_id)]) == 1
    assert main(["replay", "--site", "987654"]) == 1


def test_importing_replay_loads_no_ai_code() -> None:
    result = subprocess.run(
        [sys.executable, "-c",
         "import sys, src.replay; print('src.llm' in sys.modules, 'google.genai' in sys.modules)"],
        cwd=ROOT, capture_output=True, text=True, timeout=60, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False False"
