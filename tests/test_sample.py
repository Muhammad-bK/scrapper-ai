"""The sample run (ticket T-211)."""

import pytest
from fixture_sites import FIXTURES, fixture_fetcher, fixture_recipe

import src.sample
from src.db import connection
from src.fetch import RecordedFetcher
from src.models import Recipe, RecipeOrigin
from src.recipes import decide_recipe, get_recipe, save_recipe
from src.sample import SAMPLE_JOBS, sample_recipe
from src.sites import create_site

HOST = "careers.example.test"
LIST_URL = f"https://{HOST}/jobs?page=1"


def _save(recipe: Recipe) -> tuple[int, dict]:
    site_id = create_site(recipe.start_urls[0], "Example", [HOST])
    return site_id, save_recipe(site_id, recipe, RecipeOrigin.HAND)


def _rows(query: str) -> list[dict]:
    with connection() as conn:
        return conn.execute(query).fetchall()


def _list_fetcher(body: str) -> RecordedFetcher:
    return RecordedFetcher({LIST_URL: ("text/html", body)})


def _list_one() -> str:
    return (FIXTURES / "simple_html" / "list_1.html").read_text(encoding="utf-8")


def test_sample_of_the_first_page(db: str) -> None:
    site_id, row = _save(fixture_recipe("simple_html"))
    fetcher = fixture_fetcher("simple_html")

    sample = sample_recipe(site_id, row["version"], fetcher)

    assert len(sample["jobs"]) == 3
    assert sample["summary"] == {
        "jobs_on_first_page": 3,
        "dropped": 0,
        "site_count": 5,
        "anchors_ok": True,
        "empty_marker_seen": False,
        "full_descriptions": 3,
        "problems": [],
    }
    assert all(len(job["description"]) <= 500 for job in sample["jobs"])
    assert sample["jobs"][0]["title"] == "Working Student Backend Development"
    assert fetcher.requested == [LIST_URL, *(f"https://{HOST}/job/{n}" for n in (101, 102, 103))]
    roles = _rows("SELECT recipe_id, role FROM recorded_pages ORDER BY id")
    assert [(page["recipe_id"], page["role"]) for page in roles] == [
        (row["id"], "list"),
        (row["id"], "detail"),
        (row["id"], "detail"),
        (row["id"], "detail"),
    ]
    [run] = _rows("SELECT * FROM runs")
    assert (run["kind"], run["outcome"], run["recipe_id"]) == ("sample", "results", row["id"])
    assert (run["pages"], run["requests"]) == (1, 4)
    assert run["bytes"] > 0
    assert _rows("SELECT * FROM vacancies") == []
    assert get_recipe(site_id, row["version"])["sample"] == sample


def test_site_with_no_jobs_today(db: str) -> None:
    site_id, row = _save(fixture_recipe("empty_site"))

    sample = sample_recipe(site_id, row["version"], fixture_fetcher("empty_site"))

    assert sample["jobs"] == []
    assert sample["summary"]["empty_marker_seen"] is True
    assert sample["summary"]["problems"] == []
    assert _rows("SELECT outcome FROM runs") == [{"outcome": "successful_empty"}]


def test_missing_anchor(db: str) -> None:
    recipe = fixture_recipe("simple_html")
    site_id, row = _save(recipe)
    body = _list_one().replace('id="results"', 'id="other"')

    sample = sample_recipe(site_id, row["version"], _list_fetcher(body))

    assert sample["summary"]["anchors_ok"] is False
    assert sample["summary"]["problems"] == ["An anchor is missing on the list page."]
    assert _rows("SELECT outcome, reason FROM runs") == [
        {"outcome": "total_failure", "reason": "structure_changed"}
    ]


def test_list_page_that_cannot_be_read(db: str) -> None:
    site_id, row = _save(fixture_recipe("simple_html"))

    sample = sample_recipe(site_id, row["version"], RecordedFetcher({}))

    [problem] = sample["summary"]["problems"]
    assert problem.startswith("The list page could not be read: structure_changed")
    assert _rows("SELECT outcome FROM runs") == [{"outcome": "total_failure"}]
    assert _rows("SELECT * FROM recorded_pages") == []


def test_row_without_link_text(db: str) -> None:
    site_id, row = _save(fixture_recipe("simple_html"))
    fetcher = fixture_fetcher("simple_html")
    body = _list_one().replace(">Senior Data Engineer</a>", "></a>")
    fetcher._pages[LIST_URL] = ("text/html", body)

    sample = sample_recipe(site_id, row["version"], fetcher)

    assert sample["summary"]["dropped"] == 1
    assert sample["summary"]["problems"] == ["Items with no title or no URL: 1."]


def test_only_the_first_jobs_are_sampled_and_long_text_is_cut(db: str) -> None:
    site_id, row = _save(fixture_recipe("simple_html"))
    rows = "".join(
        f'<tr class="job-row"><td><a class="job-link" href="/job/{n}">Job {n}</a></td></tr>'
        for n in range(1, 13)
    )
    pages = {LIST_URL: ("text/html", f'<table id="results">{rows}</table>')}
    for n in range(1, 13):
        # The first job page has a short description, the others a long one.
        text = "short" if n == 1 else "word " * 200
        pages[f"https://{HOST}/job/{n}"] = ("text/html", f'<div class="job-description">{text}</div>')
    fetcher = RecordedFetcher(pages)

    sample = sample_recipe(site_id, row["version"], fetcher)

    assert len(sample["jobs"]) == SAMPLE_JOBS
    assert len(fetcher.requested) == 1 + SAMPLE_JOBS
    assert len(sample["jobs"][1]["description"]) == 500
    assert sample["summary"]["jobs_on_first_page"] == 12
    assert sample["summary"]["full_descriptions"] == SAMPLE_JOBS - 1
    assert sample["summary"]["problems"] == ["Sampled jobs with no full description: 1."]


def test_without_a_fetcher_the_live_one_gets_the_site_and_the_sample_limits(
    db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    site_id, row = _save(fixture_recipe("simple_html"))
    built = []

    def stand_in(site: int, hosts: list[str], budget: object) -> RecordedFetcher:
        built.append((site, hosts, budget._limits.model_dump()))
        return fixture_fetcher("simple_html", budget)

    monkeypatch.setattr(src.sample, "LiveFetcher", stand_in)

    sample_recipe(site_id, row["version"])

    limits = {"max_pages": 1, "max_requests": 15, "max_megabytes": 20, "max_seconds": 120}
    assert built == [(site_id, [HOST], limits)]


def test_active_recipe_is_not_sampled(db: str) -> None:
    site_id, row = _save(fixture_recipe("simple_html"))
    decide_recipe(site_id, row["version"], True, "owner-1")

    with pytest.raises(ValueError, match="recipe is not waiting for a decision"):
        sample_recipe(site_id, row["version"], fixture_fetcher("simple_html"))
    assert _rows("SELECT * FROM runs") == []


def test_missing_recipe_and_site(db: str) -> None:
    site_id, _row = _save(fixture_recipe("simple_html"))

    with pytest.raises(ValueError, match="recipe not found"):
        sample_recipe(site_id, 99, fixture_fetcher("simple_html"))
    with pytest.raises(ValueError, match="site not found"):
        sample_recipe(site_id + 1, 1, fixture_fetcher("simple_html"))
