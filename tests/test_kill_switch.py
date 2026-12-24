"""The two kill switches: one site, or all collection (ticket T-508, COL-9, SDD 13.5)."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Literal

import pytest
from fastapi.testclient import TestClient

from src.api import app
from src.cli import main
from src.collect import collect_site
from src.config import reset_settings_cache
from src.db import connection
from src.fetch import FetchError, FetchResult, RecordedFetcher
from src.models import Criteria, Reason, RecipeOrigin, TaskKind
from src.recipes import decide_recipe, save_recipe
from src.runs import get_run
from src.scheduler import due_sites, tick
from src.sites import create_site, create_watch, get_site, is_stopped, stop_all_is_set
from tests.fixture_sites import fixture_fetcher, fixture_recipe

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NOT_FOUND = {"error": "not_found", "message": "Not found.", "details": []}


@pytest.fixture
def client(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", TOKEN)
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "false")
    reset_settings_cache()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def site(db: str) -> int:
    """One active site on the `simple_html` fixture, watched by u1."""
    fixture = fixture_recipe("simple_html")
    site_id = create_site(fixture.start_urls[0], "Example", ["careers.example.test"])
    row = save_recipe(site_id, fixture, RecipeOrigin.HAND)
    decide_recipe(site_id, row["version"], True, "u1")
    create_watch(site_id, "u1", Criteria())
    return site_id


def _later() -> datetime:
    return datetime.now(UTC) + timedelta(days=30)


def _switch(client: TestClient, site_id: int, action: str, owner_id: str = "u1"):
    return client.post(f"/v1/sites/{site_id}/{action}", json={"owner_id": owner_id}, headers=AUTH)


def test_stop_and_resume_one_site(client: TestClient, site: int) -> None:
    for action, stopped in (("stop", True), ("stop", True), ("resume", False), ("resume", False)):
        response = _switch(client, site, action)
        assert (response.status_code, response.json()) == (200, {"site_id": site, "stopped": stopped})
        assert get_site(site)["stopped"] is stopped
        assert is_stopped(site) is stopped


@pytest.mark.parametrize("action", ["stop", "resume"])
def test_another_owner_gets_the_same_404_as_for_no_site(
    client: TestClient, site: int, action: str
) -> None:
    theirs, missing = _switch(client, site, action, "u2"), _switch(client, 999999, action, "u2")
    assert theirs.status_code == missing.status_code == 404
    assert theirs.json() == missing.json() == NOT_FOUND
    assert get_site(site)["stopped"] is False


def test_stop_all_and_resume_all(client: TestClient, site: int) -> None:
    assert stop_all_is_set() is False
    for path, stopped in (("stop-all", True), ("stop-all", True), ("resume-all", False)):
        response = client.post(f"/v1/{path}", headers=AUTH)
        assert (response.status_code, response.json()) == (200, {"stop_all": stopped})
        assert stop_all_is_set() is stopped
        assert is_stopped(site) is stopped


def test_the_four_routes_need_the_token(client: TestClient, site: int) -> None:
    for path in (f"sites/{site}/stop", f"sites/{site}/resume", "stop-all", "resume-all"):
        assert client.post(f"/v1/{path}", json={"owner_id": "u1"}).status_code == 401
    assert is_stopped(site) is False


def test_the_scheduler_leaves_stopped_sites_out(client: TestClient, site: int) -> None:
    assert due_sites(_later()) == [site]
    _switch(client, site, "stop")
    assert due_sites(_later()) == []
    _switch(client, site, "resume")
    client.post("/v1/stop-all", headers=AUTH)
    assert due_sites(_later()) == []
    assert tick(_later()) == 0
    client.post("/v1/resume-all", headers=AUTH)
    assert tick(_later()) == 1
    with connection() as conn:
        tasks = conn.execute("SELECT site_id FROM tasks WHERE kind = %s", (TaskKind.COLLECT,)).fetchall()
    assert [row["site_id"] for row in tasks] == [site]


def test_a_stopped_site_makes_no_request(client: TestClient, site: int) -> None:
    _switch(client, site, "stop")
    fetcher = fixture_fetcher("simple_html")
    run = get_run(collect_site(site, fetcher))
    assert (run["outcome"], run["reason"]) == ("skipped", "kill_switch")
    assert fetcher.requested == []


class _StopsAfterFirstPage:
    """The fixture pages, with the real fetcher's stop check before each request."""

    def __init__(self, inner: RecordedFetcher, site_id: int) -> None:
        self.inner, self.site_id = inner, site_id

    @property
    def budget(self):  # noqa: ANN201
        return self.inner.budget

    @budget.setter
    def budget(self, value) -> None:  # noqa: ANN001
        self.inner.budget = value

    def get(self, url: str, accept: Literal["html", "json"] = "html") -> FetchResult:
        if is_stopped(self.site_id):
            raise FetchError(Reason.KILL_SWITCH, "collection is stopped")
        result = self.inner.get(url, accept)
        if len(self.inner.requested) == 1:
            assert main(["stop-all"]) == 0
        return result


def test_a_running_collection_stops_at_its_next_page_and_closes_nothing(site: int) -> None:
    collect_site(site, fixture_fetcher("simple_html"))
    with connection() as conn:
        conn.execute("UPDATE vacancies SET missed_runs = 1")  # one more complete miss would close
    inner = fixture_fetcher("simple_html")

    run = get_run(collect_site(site, _StopsAfterFirstPage(inner, site)))

    assert len(inner.requested) == 1
    assert (run["outcome"], run["reason"], run["complete"]) == ("partial_coverage", "kill_switch", False)
    with connection() as conn:
        closed = conn.execute("SELECT count(*) AS n FROM vacancies WHERE status = 'closed'").fetchone()
    assert closed["n"] == 0
    assert get_site(site)["consecutive_failures"] == 0


def test_the_commands_print_the_new_state(site: int, capsys: pytest.CaptureFixture[str]) -> None:
    for argv, line, stopped in (
        (["stop", "--site", str(site)], f"site {site} stopped=true", True),
        (["resume", "--site", str(site)], f"site {site} stopped=false", False),
        (["stop-all"], "stop_all=true", True),
        (["resume-all"], "stop_all=false", False),
    ):
        assert main(argv) == 0
        assert capsys.readouterr().out.strip() == line
        assert is_stopped(site) is stopped
    assert main(["stop", "--site", "999999"]) == 1
    assert capsys.readouterr().err.strip() == "error: not found"
