"""Site census (E-02): every site here is invented. No test uses the network."""

import csv
from pathlib import Path

import pytest

import src.assess
from experiments import census
from src.config import reset_settings_cache
from src.fetch import RecordedFetcher

PAGES = Path(__file__).resolve().parent.parent / "data" / "fixtures" / "assess"
SITES = {
    "https://one.example.test/jobs": "list.html",
    "https://two.example.test/jobs": "posting.html",
    "https://three.example.test/jobs": "login.html",
}


@pytest.fixture
def fetched(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Answer from fixture pages instead of the network. Returns the URLs that were asked for."""
    requested: list[str] = []
    pages = {url: ("text/html", (PAGES / name).read_text(encoding="utf-8")) for url, name in SITES.items()}

    class Fetcher(RecordedFetcher):
        def get(self, url: str, accept: str = "html"):
            requested.append(url)
            return super().get(url, accept)

    monkeypatch.setattr(src.assess, "LiveFetcher", lambda *args: Fetcher(pages))
    return requested


@pytest.fixture
def ready(db: str, monkeypatch: pytest.MonkeyPatch) -> str:
    """A test database that the name check accepts, and a contact."""
    monkeypatch.setattr(census, "name_is_experiment", lambda name: name.startswith("job_scraper_test_"))
    monkeypatch.setenv("SCRAPER_CONTACT", "census@example.test")
    reset_settings_cache()
    return db


def site_list(tmp_path: Path, *lines: str) -> Path:
    path = tmp_path / "sites.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def row(**values: object) -> dict:
    base = {
        "host": "a.example.test",
        "reachable": True,
        "allowed": True,
        "platform": None,
        "structured_data": False,
        "job_links": 0,
        "needs_login": False,
        "needs_browser": False,
        "redirect_host": None,
        "supported": True,
        "reason": None,
    }
    return base | values


def test_summarise_counts_six_rows() -> None:
    rows = [
        row(platform="greenhouse", structured_data=True),
        row(platform="greenhouse"),
        row(structured_data=True),
        row(supported=False, needs_login=True, reason="The page needs a login."),
        row(reachable=False, supported=False, redirect_host="b.example.test", reason="Redirects to b."),
        row(reachable=False, allowed=False, supported=False, reason="Not allowed."),
    ]
    assert census.summarise(rows) == {
        "total": 6,
        "supported": 3,
        "unsupported": {"The page needs a login.": 1, census.REDIRECT_LABEL: 1, "Not allowed.": 1},
        "structured_data": 2,
        "platforms": {"greenhouse": 2},
        "custom_built": 2,
    }


def test_run_writes_one_row_per_site(
    ready: str, fetched: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "output" / "census.csv"
    census.main(["--input", str(site_list(tmp_path, *SITES)), "--out", str(out)])

    with out.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assert list(rows[0]) == census.COLUMNS
    assert [r["host"] for r in rows] == ["one.example.test", "two.example.test", "three.example.test"]
    assert [r["supported"] for r in rows] == ["true", "true", "false"]
    assert rows[1]["structured_data"] == "true"
    assert rows[0]["job_links"] == "10"
    assert rows[2]["reason"] == "The page needs a login."
    assert fetched == list(SITES)
    printed = capsys.readouterr().out
    assert "Sites in total: 3" in printed and "example.test" not in printed


@pytest.mark.parametrize("name", ["job_scraper", "job_scraper_exp_old", ""])
def test_other_database_names_are_refused(name: str) -> None:
    assert not census.name_is_experiment(name)


def test_wrong_database_stops_before_any_request(
    db: str, fetched: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCRAPER_CONTACT", "census@example.test")
    reset_settings_cache()
    out = tmp_path / "census.csv"
    with pytest.raises(SystemExit, match="_exp"):
        census.main(["--input", str(site_list(tmp_path, *SITES)), "--out", str(out)])
    assert fetched == [] and not out.exists()


def test_missing_contact_stops_before_any_request(
    ready: str, fetched: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCRAPER_CONTACT", "")
    reset_settings_cache()
    with pytest.raises(SystemExit, match="SCRAPER_CONTACT"):
        census.run_census(site_list(tmp_path, *SITES), tmp_path / "census.csv")
    assert fetched == []


def test_a_known_url_is_not_assessed_twice(ready: str, fetched: list[str], tmp_path: Path) -> None:
    url = "https://one.example.test/jobs"
    out = tmp_path / "census.csv"
    first = census.run_census(site_list(tmp_path, url, url + "/"), out)
    second = census.run_census(site_list(tmp_path, url), out)
    assert fetched == [url]
    assert first == second == census.read_rows(out)


def test_a_stored_site_without_an_assessment_is_assessed(
    ready: str, fetched: list[str], tmp_path: Path
) -> None:
    url = "https://one.example.test/jobs"
    census.create_site(url, "one", [])
    census.run_census(site_list(tmp_path, url), tmp_path / "census.csv")
    assert fetched == [url]


def test_bad_lines_are_left_out(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = site_list(tmp_path, "# a note", "", "one.example.test/jobs", "http://[", "https://a.example.test")
    assert census.read_urls(path) == ["https://a.example.test"]
    assert "Line 3" in capsys.readouterr().out


def test_summary_only_reads_the_csv_and_asks_nothing(
    ready: str, fetched: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "census.csv"
    census.run_census(site_list(tmp_path, *SITES), out)
    fetched.clear()
    census.main(["--summary-only", "--out", str(out)])
    assert fetched == []
    assert "Supported: 2" in capsys.readouterr().out
