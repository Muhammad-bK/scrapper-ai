"""Freshness benchmark (E-03): every site and job here is invented. No test uses the network."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from experiments import census, freshness_report, snapshot
from src.config import reset_settings_cache
from src.sites import find_site_by_url
from tests.fixture_sites import FIXTURES, fixture_fetcher

START = datetime(2026, 1, 5, tzinfo=UTC)

# Eight snapshots, six hours apart. "a" stays. "b" is missing once, "c" twice. "d" is seen once (hour 6),
# "e" from hour 18 to hour 24. "f" appears at the end.
SERIES = ["abc", "abcd", "ac", "abe", "abe", "ac", "abc", "abcf"]


def line(index: int, jobs: str, site: str = "one.yaml", **values: object) -> dict:
    base = {
        "time": (START + timedelta(hours=6 * index)).isoformat(),
        "site": site,
        "anchors_ok": True,
        "stopped_by": "end",
        "site_count": None,
        "keys": list(jobs),
    }
    return base | values


def series(*runs: str) -> list[dict]:
    return [line(index, keys) for index, keys in enumerate(runs)]


def test_lifetimes() -> None:
    # Only "d" and "e" were seen both to appear and to vanish.
    assert freshness_report.lifetimes(series(*SERIES)) == {"one.yaml": [0.0, 6.0]}


def test_flicker() -> None:
    # "b" is missing at hour 12 only, and again at hour 30 only. "c" is missing at hours 18 and 24.
    assert freshness_report.flicker(series(*SERIES)) == {"one.yaml": 1}


def test_one_missing_snapshot_is_flicker_and_two_are_not() -> None:
    assert freshness_report.flicker(series("a", "x", "a")) == {"one.yaml": 1}
    assert freshness_report.flicker(series("a", "x", "x", "a")) == {"one.yaml": 0}


@pytest.mark.parametrize(("hours", "missed"), [(6, 0), (12, 1), (24, 1)])
def test_missed_at_interval(hours: int, missed: int) -> None:
    # Every 12 hours reads hours 0, 12, 24, 36: "d" is missed, "e" is not. Every 24 hours reads 0 and 24.
    assert freshness_report.missed_at_interval(series(*SERIES), hours) == {"one.yaml": missed}


def test_a_snapshot_a_few_minutes_early_still_counts() -> None:
    lines = series("a", "ab", "a")
    lines[1]["time"] = (START + timedelta(hours=5, minutes=50)).isoformat()
    assert freshness_report.missed_at_interval(lines, 6) == {"one.yaml": 0}


def test_count_agreement() -> None:
    counts = [3, 4, 2, 5, 3, None, 3, 4]
    lines = [line(index, keys, site_count=counts[index]) for index, keys in enumerate(SERIES)]
    lines.append(line(0, "a", site="two.yaml"))
    assert freshness_report.count_agreement(lines) == {"one.yaml": 6 / 7}


@pytest.mark.parametrize(
    "failed",
    [
        {"stopped_by": "error", "keys": []},
        {"stopped_by": "limit", "keys": ["a"]},
        {"anchors_ok": False, "keys": []},
        {"keys": []},  # no job found, and the site does not say it has none
    ],
)
def test_an_incomplete_snapshot_removes_no_job(failed: dict) -> None:
    lines = [line(0, "ab"), line(1, "ab", **failed), line(2, "ab")]
    assert freshness_report.flicker(lines) == {"one.yaml": 0}
    assert freshness_report.changes_per_day(lines) == {"one.yaml": (0.0, 0.0)}


def test_report_uses_letters_and_prints_no_site_or_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "snapshots.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in series(*SERIES)), encoding="utf-8")
    template = Path(census.__file__).parent / "audit_template.csv"
    audit = tmp_path / "audit.csv"
    audit.write_text(
        template.read_text(encoding="utf-8") + "2026-01-05,one.yaml,20,19,1,40,39\n", encoding="utf-8"
    )
    freshness_report.main(["--snapshots", str(path), "--audit", str(audit)])
    printed = capsys.readouterr().out
    assert "Site A" in printed and "one.yaml" not in printed
    assert "median 3.0, shortest 0.0" in printed
    assert "recall 95.0%, field accuracy 97.5%" in printed


@pytest.fixture
def ready(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """A test database that the name check accepts, a contact, and fixture pages for the network."""
    monkeypatch.setattr(census, "name_is_experiment", lambda name: name.startswith("job_scraper_test_"))
    monkeypatch.setenv("SCRAPER_CONTACT", "snapshot@example.test")
    reset_settings_cache()
    monkeypatch.setattr(
        snapshot, "LiveFetcher", lambda _site, _hosts, budget: fixture_fetcher("checks", budget)
    )


def recipe_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "recipes"
    folder.mkdir()
    (folder / "one.yaml").write_bytes((FIXTURES / "checks" / "recipe.yaml").read_bytes())
    return folder


def test_snapshot_writes_one_line_with_keys_and_no_titles(ready: None, tmp_path: Path) -> None:
    out = tmp_path / "output" / "snapshots.jsonl"
    folder = recipe_folder(tmp_path)
    snapshot.main(["--recipes", str(folder), "--out", str(out)])

    [written] = freshness_report.read_snapshots(out)
    assert set(written) == {"time", "site", "anchors_ok", "stopped_by", "site_count", "keys"}
    assert (written["site"], written["anchors_ok"], written["stopped_by"]) == ("one.yaml", True, "end")
    assert written["keys"] and all(key.startswith("url:") for key in written["keys"])

    listed = fixture_fetcher("checks").get("https://careers.example.test/checks/jobs").text
    titles = [part.split(">", 1)[1].split("<", 1)[0] for part in listed.split('class="job-link"')[1:]]
    assert titles and not any(title in out.read_text(encoding="utf-8") for title in titles)

    # A second run adds a line and uses the same site row.
    site = find_site_by_url("https://careers.example.test/checks/jobs")
    snapshot.main(["--recipes", str(folder), "--out", str(out)])
    assert len(freshness_report.read_snapshots(out)) == 2
    assert find_site_by_url("https://careers.example.test/checks/jobs")["id"] == site["id"]


def test_snapshot_refuses_another_database_name(
    db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCRAPER_CONTACT", "snapshot@example.test")
    reset_settings_cache()
    out = tmp_path / "snapshots.jsonl"
    with pytest.raises(SystemExit, match="_exp"):
        snapshot.main(["--recipes", str(recipe_folder(tmp_path)), "--out", str(out)])
    assert not out.exists()
