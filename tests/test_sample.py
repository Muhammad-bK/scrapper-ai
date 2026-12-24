"""The sample run (tickets T-211 and T-407): every sample comes with a check report."""

import pytest
from fixture_sites import FIXTURES, fixture_fetcher, fixture_recipe

import src.sample
from src.db import connection
from src.fetch import RecordedFetcher
from src.models import Recipe, RecipeOrigin
from src.recipes import decide_recipe, get_recipe, save_recipe
from src.sample import sample_recipe, store_validated
from src.sites import create_site
from src.validate import CHECK_LIMITS, SAMPLE_SIZE, Check, ValidationReport

HOST = "careers.example.test"
LIST_URL = f"https://{HOST}/jobs?page=1"
LIST_URL_2 = f"https://{HOST}/jobs?page=2"


def _save(recipe: Recipe) -> tuple[int, dict]:
    site_id = create_site(recipe.start_urls[0], "Example", [HOST])
    return site_id, save_recipe(site_id, recipe, RecipeOrigin.HAND)


def _rows(query: str) -> list[dict]:
    with connection() as conn:
        return conn.execute(query).fetchall()


def _list_one() -> str:
    return (FIXTURES / "simple_html" / "list_1.html").read_text(encoding="utf-8")


def _wrong_anchor() -> Recipe:
    data = fixture_recipe("simple_html").model_dump(mode="json")
    data["listing"]["anchors"] = [{"css": "table#nowhere"}]
    return Recipe.model_validate(data)


def test_sample_runs_the_checks(db: str) -> None:
    site_id, row = _save(fixture_recipe("simple_html"))
    fetcher = fixture_fetcher("simple_html")

    sample = sample_recipe(site_id, row["version"], fetcher)

    # The checks read two list pages, so the jobs of both are in the sample.
    assert len(sample["jobs"]) == 5
    assert sample["summary"] == {
        "jobs_on_first_page": 3,
        "site_count": 5,
        "dropped": 0,
        "full_descriptions": 4,
        "anchors_ok": True,
        "empty_marker_seen": False,
        "problems": [],
    }
    assert all(len(job["description"]) <= 500 for job in sample["jobs"])
    assert sample["jobs"][0]["title"] == "Working Student Backend Development"
    assert fetcher.requested == [
        LIST_URL,
        LIST_URL_2,
        *(f"https://{HOST}/job/{n}" for n in (101, 102, 103, 104, 105)),
    ]
    roles = _rows("SELECT recipe_id, role FROM recorded_pages ORDER BY id")
    assert [(page["recipe_id"], page["role"]) for page in roles] == [
        (row["id"], "list"),
        (row["id"], "list"),
        *[(row["id"], "detail")] * 5,
    ]
    [run] = _rows("SELECT * FROM runs")
    assert (run["kind"], run["outcome"], run["reason"], run["recipe_id"]) == (
        "sample", "results", "none", row["id"],
    )
    assert (run["pages"], run["requests"]) == (2, 7)
    assert run["bytes"] > 0
    assert _rows("SELECT * FROM vacancies") == []
    stored = get_recipe(site_id, row["version"])
    assert stored["sample"] == sample
    assert stored["validation"]["passed"] is True
    assert stored["validation"]["unproven"] is False
    assert [check["name"] for check in stored["validation"]["checks"]][0] == "hosts"


def test_a_passing_recipe_is_approved_and_proven(db: str) -> None:
    site_id, row = _save(fixture_recipe("simple_html"))
    sample_recipe(site_id, row["version"], fixture_fetcher("simple_html"))

    decided = decide_recipe(site_id, row["version"], True, "owner-1")

    assert (decided["state"], decided["proven"]) == ("active", True)


def test_site_with_no_jobs_today_is_unproven(db: str) -> None:
    site_id, row = _save(fixture_recipe("empty_site"))

    sample = sample_recipe(site_id, row["version"], fixture_fetcher("empty_site"))

    assert sample["jobs"] == []
    assert sample["summary"]["empty_marker_seen"] is True
    assert sample["summary"]["problems"] == []
    assert _rows("SELECT outcome, reason FROM runs") == [{"outcome": "successful_empty", "reason": "none"}]
    validation = get_recipe(site_id, row["version"])["validation"]
    assert (validation["passed"], validation["unproven"]) == (True, True)

    decided = decide_recipe(site_id, row["version"], True, "owner-1")

    assert (decided["state"], decided["proven"]) == ("active", False)


def test_wrong_anchor_fails_the_checks(db: str) -> None:
    site_id, row = _save(_wrong_anchor())

    sample = sample_recipe(site_id, row["version"], fixture_fetcher("simple_html"))

    assert sample["jobs"] == []
    assert sample["summary"]["anchors_ok"] is False
    assert any("anchor" in problem for problem in sample["summary"]["problems"])
    assert get_recipe(site_id, row["version"])["validation"]["passed"] is False
    assert _rows("SELECT outcome, reason FROM runs") == [
        {"outcome": "total_failure", "reason": "validation_failed"}
    ]


def test_list_page_that_cannot_be_read(db: str) -> None:
    site_id, row = _save(fixture_recipe("simple_html"))

    sample = sample_recipe(site_id, row["version"], RecordedFetcher({}))

    [problem] = sample["summary"]["problems"]
    assert problem.startswith("The first list page could not be read")
    assert _rows("SELECT outcome, reason FROM runs") == [
        {"outcome": "total_failure", "reason": "validation_failed"}
    ]
    assert _rows("SELECT * FROM recorded_pages") == []


def test_row_without_link_text(db: str) -> None:
    site_id, row = _save(fixture_recipe("simple_html"))
    fetcher = fixture_fetcher("simple_html")
    body = _list_one().replace(">Senior Data Engineer</a>", "></a>")
    fetcher._pages[LIST_URL] = ("text/html", body)

    sample = sample_recipe(site_id, row["version"], fetcher)

    assert sample["summary"]["dropped"] == 1
    problems = sample["summary"]["problems"]
    assert problems[0].startswith("1 of 5 items have no title or no URL")
    assert get_recipe(site_id, row["version"])["validation"]["passed"] is False


def test_only_the_first_jobs_are_sampled_and_long_text_is_cut(db: str) -> None:
    site_id, row = _save(fixture_recipe("simple_html"))
    rows = "".join(
        f'<tr class="job-row"><td><a class="job-link" href="/job/{n}">Job {n}</a></td></tr>'
        for n in range(1, 13)
    )
    list_page = f'<span class="total">12 jobs</span><table id="results">{rows}</table>'
    pages = {LIST_URL: ("text/html", list_page)}
    for n in range(1, 13):
        # The first job page has a short description, the others a long one.
        text = "short" if n == 1 else "word " * 200
        pages[f"https://{HOST}/job/{n}"] = ("text/html", f'<div class="job-description">{text}</div>')
    fetcher = RecordedFetcher(pages)

    sample = sample_recipe(site_id, row["version"], fetcher)

    assert len(sample["jobs"]) == SAMPLE_SIZE
    detail_requests = [url for url in fetcher.requested if "/job/" in url]
    assert detail_requests == [f"https://{HOST}/job/{n}" for n in range(1, 6)]
    assert len(sample["jobs"][1]["description"]) == 500
    assert sample["summary"]["jobs_on_first_page"] == 12
    assert sample["summary"]["full_descriptions"] == 4
    assert sample["summary"]["problems"] == []
    roles = [page["role"] for page in _rows("SELECT role FROM recorded_pages ORDER BY id")]
    assert roles == ["list"] + ["detail"] * 5


def test_store_validated_writes_the_sample_the_report_and_the_pages(db: str) -> None:
    _site_id, row = _save(fixture_recipe("simple_html"))
    report = ValidationReport(
        passed=False,
        unproven=False,
        checks=[
            Check(name="anchors", passed=True, detail="Every anchor is on the first list page."),
            Check(name="details", passed=False, detail="0 of 2 sampled jobs have a description."),
        ],
        sample=[{"title": "Invented Job", "url": f"https://{HOST}/job/1"}],
        jobs_on_first_page=1,
        site_count=None,
        dropped=0,
        full_descriptions=0,
        list_pages=1,
    )
    pages = [
        (LIST_URL, "text/html", "<p>list</p>"),
        (f"https://{HOST}/job/1", "text/html", "<p>one</p>"),
        (f"https://{HOST}/job/2", "text/html", "<p>two</p>"),
    ]

    sample = store_validated(row, report, pages)

    assert sample == {
        "jobs": report.sample,
        "summary": {
            "jobs_on_first_page": 1,
            "site_count": None,
            "dropped": 0,
            "full_descriptions": 0,
            "anchors_ok": True,
            "empty_marker_seen": False,
            "problems": ["0 of 2 sampled jobs have a description."],
        },
    }
    stored = get_recipe(row["site_id"], row["version"])
    assert stored["sample"] == sample
    assert stored["validation"] == report.model_dump(mode="json")
    recorded = _rows("SELECT recipe_id, role FROM recorded_pages ORDER BY id")
    assert [(page["recipe_id"], page["role"]) for page in recorded] == [
        (row["id"], "list"),
        (row["id"], "detail"),
        (row["id"], "detail"),
    ]


def test_without_a_fetcher_the_live_one_gets_the_site_and_the_check_limits(
    db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    site_id, row = _save(fixture_recipe("simple_html"))
    built = []

    def stand_in(site: int, hosts: list[str], budget: object) -> RecordedFetcher:
        built.append((site, hosts, budget._limits.model_dump()))
        return fixture_fetcher("simple_html", budget)

    monkeypatch.setattr(src.sample, "LiveFetcher", stand_in)

    sample_recipe(site_id, row["version"])

    assert built == [(site_id, [HOST], CHECK_LIMITS.model_dump())]
    [run] = _rows("SELECT pages, requests FROM runs")
    assert (run["pages"], run["requests"]) == (2, 7)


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
