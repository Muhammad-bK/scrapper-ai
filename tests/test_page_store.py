"""Recorded pages: recording, scrubbing, storing and replaying (ticket T-210, RCP-7, SEC-8)."""

import pytest

from src.budget_run import RunBudget
from src.db import connection
from src.engine import list_pass
from src.fetch import FetchError, RecordedFetcher
from src.models import Limits, Reason, RecipeOrigin
from src.page_store import (
    RecordingFetcher,
    replay_fetcher,
    save_recorded_pages,
    scrub_page,
    url_hash,
    url_shown,
)
from src.recipes import save_recipe
from src.sites import create_site
from tests.fixture_sites import fixture_fetcher, fixture_recipe

HOST = "careers.example.test"
BASE = f"https://{HOST}"
PAGE_1 = f"{BASE}/jobs?page=1"
PAGE_2 = f"{BASE}/jobs?page=2"

HTML = """<!DOCTYPE html><html><head>
<meta name="csrf-token" content="secret-meta">
<meta charset="utf-8">
<script>var key = "secret-script";</script>
<script type="application/ld+json">{"@type": "JobPosting", "note": "<!-- kept -->"}</script>
</head><body>
<!-- secret-comment -->
<input type="hidden" name="state" value="secret-hidden">
<input type="text" name="q" value="visible">
<a href="/jobs?page=2">Next</a>
</body></html>"""


def test_recording_keeps_pages_in_order_and_nothing_for_a_failure() -> None:
    fetcher = RecordingFetcher(fixture_fetcher("simple_html"))
    first = fetcher.get(PAGE_1)
    second = fetcher.get(PAGE_2)
    expected = [(PAGE_1, "text/html", first.text), (PAGE_2, "text/html", second.text)]
    assert fetcher.pages == expected
    with pytest.raises(FetchError):
        fetcher.get(f"{BASE}/nothing")
    assert fetcher.pages == expected


def test_setting_the_budget_sets_it_on_the_inner_fetcher() -> None:
    inner = fixture_fetcher("simple_html")
    fetcher = RecordingFetcher(inner)
    assert fetcher.budget is None
    budget = RunBudget(Limits())
    fetcher.budget = budget
    assert inner.budget is budget
    assert fetcher.budget is budget


def test_url_hash_and_url_shown() -> None:
    assert url_hash(PAGE_1) != url_hash(PAGE_2)
    assert len(url_hash(PAGE_1)) == 64
    assert url_shown(PAGE_1) == url_shown(PAGE_2) == f"{BASE}/jobs"
    assert url_shown(f"{BASE}/jobs#top?x=1") == f"{BASE}/jobs"


def test_scrub_page_removes_secrets_and_keeps_links_and_job_data() -> None:
    result = scrub_page(HTML, "text/html; charset=utf-8")
    assert "secret" not in result
    assert "csrf" not in result
    assert '<script type="application/ld+json">{"@type": "JobPosting", "note": "<!-- kept -->"}' in result
    assert '<input type="hidden" name="state" value="">' in result
    assert '<input type="text" name="q" value="visible">' in result
    assert '<meta charset="utf-8">' in result
    assert '<a href="/jobs?page=2">Next</a>' in result
    assert result.startswith("<!DOCTYPE html>")


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        ("a<SCRIPT>x = '</p>'</SCRIPT >b", "ab"),
        ('a<script data-x="</script>">x</script>b', "ab"),
        ("a<script><!--w('<script></script>')--></script>b", "ab"),
        ("a<script>never closed", "a"),
        ("a<!-- never closed", "a"),
        ("a<!-->b<!--->c<!-- x --!>d", "abcd"),
        ('<p title="<!-- no -->">b</p>', '<p title="<!-- no -->">b</p>'),
        ("<textarea><!-- text --></textarea>", "<textarea><!-- text --></textarea>"),
        ("<title>unclosed<script>x</script>", "<title>unclosed"),
        ('<script src="/a.js"/><p>b</p>', "<p>b</p>"),
        ("a<?pi secret?><!x secret>b", "ab"),
        ("<INPUT VALUE=abc TYPE=Hidden>", '<INPUT VALUE="" TYPE=Hidden>'),
        ("<meta content=x name=AuthToken>b", "b"),
        ('a<input type="hidden" value="never closed', "a"),
        ("1 < 2 and <3", "1 < 2 and <3"),
    ],
)
def test_scrub_page_reads_markup_as_a_browser_does(page: str, expected: str) -> None:
    assert scrub_page(page, "text/html") == expected


def test_scrub_page_leaves_json_alone() -> None:
    text = '{"html": "<script>x</script><!-- c -->"}'
    assert scrub_page(text, "application/json") == text


@pytest.mark.parametrize("content_type", ["text/html", "application/json"])
def test_scrub_page_cuts_a_long_body(content_type: str) -> None:
    assert len(scrub_page("x" * 2_000_000, content_type)) == 1_000_000


@pytest.fixture
def recipe_id(db: str) -> int:
    site_id = create_site(f"{BASE}/jobs", "Example", [HOST])
    return save_recipe(site_id, fixture_recipe("simple_html"), RecipeOrigin.HAND)["id"]


def page(number: int, body: str = "<p>job</p>") -> tuple[str, str, str, str]:
    return f"{BASE}/jobs?page={number}", "list", "text/html", body


def rows(recipe_id: int) -> list[dict]:
    with connection() as conn:
        return conn.execute(
            "SELECT * FROM recorded_pages WHERE recipe_id = %s ORDER BY id", (recipe_id,)
        ).fetchall()


def test_saving_stores_hash_shown_url_and_scrubbed_body(recipe_id: int) -> None:
    assert save_recorded_pages(recipe_id, [page(1, HTML), page(2), page(3)]) == 3
    stored = rows(recipe_id)
    assert [row["url_shown"] for row in stored] == [f"{BASE}/jobs"] * 3
    assert stored[0]["url_hash"] == url_hash(PAGE_1)
    assert stored[0]["role"] == "list"
    assert stored[0]["body"] == scrub_page(HTML, "text/html")


def test_saving_again_replaces_the_old_rows(recipe_id: int) -> None:
    save_recorded_pages(recipe_id, [page(1), page(2), page(3)])
    assert save_recorded_pages(recipe_id, [page(4)]) == 1
    assert [row["url_hash"] for row in rows(recipe_id)] == [url_hash(page(4)[0])]


def test_at_most_twelve_pages_are_stored(recipe_id: int) -> None:
    assert save_recorded_pages(recipe_id, [page(n) for n in range(20)]) == 12
    assert len(rows(recipe_id)) == 12


def test_the_same_url_twice_is_stored_once_and_the_first_wins(recipe_id: int) -> None:
    assert save_recorded_pages(recipe_id, [page(1, "first"), page(1, "second")]) == 1
    assert [row["body"] for row in rows(recipe_id)] == ["first"]


def test_a_nul_character_does_not_stop_the_save(recipe_id: int) -> None:
    assert save_recorded_pages(recipe_id, [page(1, "a\x00b")]) == 1
    assert rows(recipe_id)[0]["body"] == "ab"


def test_replay_answers_saved_pages_and_refuses_others(recipe_id: int) -> None:
    save_recorded_pages(recipe_id, [page(1, HTML)])
    fetcher = replay_fetcher(recipe_id)
    result = fetcher.get(PAGE_1)
    assert result.text == scrub_page(HTML, "text/html")
    assert (result.url, result.status, result.content_type) == (PAGE_1, 200, "text/html")
    with pytest.raises(FetchError) as caught:
        fetcher.get(PAGE_2)
    assert caught.value.reason is Reason.STRUCTURE_CHANGED
    assert caught.value.status == 404
    assert caught.value.detail == "not recorded"


def test_replay_honours_a_budget(recipe_id: int) -> None:
    save_recorded_pages(recipe_id, [page(1)])
    budget = RunBudget(Limits(max_requests=1))
    fetcher = replay_fetcher(recipe_id, budget)
    fetcher.get(PAGE_1)
    assert budget.requests == 1
    with pytest.raises(FetchError) as caught:
        fetcher.get(PAGE_1)
    assert caught.value.reason is Reason.LIMIT_REACHED


def test_a_list_pass_over_replayed_pages_reads_the_same_jobs(recipe_id: int) -> None:
    recipe = fixture_recipe("simple_html")

    def run(fetcher: RecordedFetcher | RecordingFetcher):
        budget = RunBudget(recipe.limits, clock=lambda: 0.0)
        fetcher.budget = budget
        return list_pass(recipe, fetcher, budget)

    recorder = RecordingFetcher(fixture_fetcher("simple_html"))
    live = run(recorder)
    save_recorded_pages(recipe_id, [(url, "list", kind, body) for url, kind, body in recorder.pages])

    replayed = run(replay_fetcher(recipe_id))
    assert len(replayed.jobs) == 5
    assert replayed.jobs == live.jobs
    assert replayed.stopped_by == "end"
