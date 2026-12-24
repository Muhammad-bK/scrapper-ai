"""Operator commands (ticket T-304, SDD 2 and 10.1). No network: the live fetcher is replaced by fixtures."""

import json
from pathlib import Path

import pytest
import yaml

import src.cli
import src.collect
import src.sample
from src.budget_run import RunBudget
from src.cli import main
from src.config import reset_settings_cache
from src.recipes import get_recipe
from src.sites import get_site, get_watch
from tests.fixture_sites import FIXTURES, fixture_fetcher

RECIPE_FILE = str(FIXTURES / "simple_html" / "recipe.yaml")
SITE_URL = "https://careers.example.test/jobs"


def _stand_in(site_id: int, allowed_hosts: list[str], budget: RunBudget):  # noqa: ANN202
    return fixture_fetcher("simple_html", budget)


@pytest.fixture
def cli(db: str, monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """A fresh database, a contact, and fixture pages in place of every live fetch."""
    monkeypatch.setenv("SCRAPER_CONTACT", "ops@example.test")
    reset_settings_cache()
    monkeypatch.setattr(src.sample, "LiveFetcher", _stand_in)
    monkeypatch.setattr(src.collect, "LiveFetcher", _stand_in)
    return monkeypatch


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def _site_with_recipe(capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(capsys, "add-site", "--url", SITE_URL, "--name", "Example Ltd")[0] == 0
    assert _run(capsys, "load-recipe", "--site", "1", "--file", RECIPE_FILE)[0] == 0


def _sampled(capsys: pytest.CaptureFixture[str]) -> None:
    _site_with_recipe(capsys)
    assert _run(capsys, "sample", "--site", "1", "--version", "1")[0] == 0


def test_add_site_stores_the_url_host(cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = _run(capsys, "add-site", "--url", SITE_URL, "--name", "Example Ltd")
    assert code == 0
    assert out.strip() == "site 1"
    assert get_site(1)["allowed_hosts"] == ["careers.example.test"]


def test_add_site_with_another_host_stores_both(
    cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, _ = _run(
        capsys, "add-site", "--url", SITE_URL, "--name", "Example Ltd", "--host", "api.example.test"
    )
    assert code == 0
    assert set(get_site(1)["allowed_hosts"]) == {"careers.example.test", "api.example.test"}


def test_add_watch_stores_the_criteria_file(
    cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    _run(capsys, "add-site", "--url", SITE_URL, "--name", "Example Ltd")
    criteria = tmp_path / "criteria.json"
    criteria.write_text(json.dumps({"role_keywords": ["Engineer"], "remote": True}))
    code, out, _ = _run(capsys, "add-watch", "--site", "1", "--owner", "owner-a", "--criteria", str(criteria))
    assert code == 0
    assert out.strip() == "watch 1"
    stored = get_watch(1)["criteria"]
    assert stored["role_keywords"] == ["Engineer"]
    assert stored["remote"] is True


def test_add_watch_without_a_file_has_empty_criteria(
    cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _run(capsys, "add-site", "--url", SITE_URL, "--name", "Example Ltd")
    assert _run(capsys, "add-watch", "--site", "1", "--owner", "owner-a")[0] == 0
    assert get_watch(1)["criteria"]["role_keywords"] == []


def test_add_watch_refuses_an_unknown_key(
    cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    _run(capsys, "add-site", "--url", SITE_URL, "--name", "Example Ltd")
    criteria = tmp_path / "criteria.json"
    criteria.write_text(json.dumps({"salary_wish": "secret-value"}))
    code, out, err = _run(
        capsys, "add-watch", "--site", "1", "--owner", "owner-a", "--criteria", str(criteria)
    )
    assert code == 1
    assert out == ""
    assert err.startswith("error: ")
    assert "secret-value" not in err  # the rejected input is not echoed
    assert "Traceback" not in err
    assert get_watch(1) is None


def test_load_recipe_prints_the_proposed_version(
    cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _run(capsys, "add-site", "--url", SITE_URL, "--name", "Example Ltd")
    code, out, _ = _run(capsys, "load-recipe", "--site", "1", "--file", RECIPE_FILE)
    assert code == 0
    assert out.strip() == "recipe version 1 (proposed)"


def test_sample_prints_five_titles(cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _site_with_recipe(capsys)
    code, out, _ = _run(capsys, "sample", "--site", "1", "--version", "1")
    assert code == 0
    assert "jobs_on_first_page: 3" in out
    assert "problem:" not in out
    titles = out.split("titles (5):\n", 1)[1].splitlines()
    assert len(titles) == 5
    assert all(title.startswith("  ") and title.strip() for title in titles)


def test_sample_needs_a_contact(cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _site_with_recipe(capsys)
    cli.delenv("SCRAPER_CONTACT")
    reset_settings_cache()
    code, _, err = _run(capsys, "sample", "--site", "1", "--version", "1")
    assert code == 1
    assert err.strip() == "error: SCRAPER_CONTACT is not set"
    assert get_recipe(1, 1)["sample"] is None


def test_show_sample_prints_json_with_a_summary(
    cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _sampled(capsys)
    code, out, _ = _run(capsys, "show-sample", "--site", "1", "--version", "1")
    assert code == 0
    assert "summary" in json.loads(out)


def test_approve_refuses_a_version_with_no_sample(
    cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _site_with_recipe(capsys)
    code, out, err = _run(capsys, "approve", "--site", "1", "--version", "1", "--owner", "owner-a")
    assert code == 1
    assert out == ""
    assert err.startswith("error: the sample is not ready yet")
    assert get_recipe(1, 1)["state"] == "proposed"


def test_approve_refuses_a_version_that_failed_its_checks(
    cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    recipe = yaml.safe_load(Path(RECIPE_FILE).read_text(encoding="utf-8"))
    recipe["listing"]["anchors"] = [{"css": "table#nowhere"}]
    recipe_file = tmp_path / "wrong_anchor.yaml"
    recipe_file.write_text(yaml.safe_dump(recipe), encoding="utf-8")
    assert _run(capsys, "add-site", "--url", SITE_URL, "--name", "Example Ltd")[0] == 0
    assert _run(capsys, "load-recipe", "--site", "1", "--file", str(recipe_file))[0] == 0
    code, out, _ = _run(capsys, "sample", "--site", "1", "--version", "1")
    assert code == 0
    assert "problem: An anchor is missing" in out

    code, out, err = _run(capsys, "approve", "--site", "1", "--version", "1", "--owner", "owner-a")

    assert code == 1
    assert out == ""
    assert err.strip() == "error: this recipe failed its checks"
    assert get_recipe(1, 1)["state"] == "proposed"
    code, out, _ = _run(capsys, "reject", "--site", "1", "--version", "1", "--owner", "owner-a")
    assert code == 0
    assert "is rejected" in out


def test_approve_then_collect_then_pull(cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _sampled(capsys)
    _run(capsys, "add-watch", "--site", "1", "--owner", "owner-a")
    code, out, _ = _run(capsys, "approve", "--site", "1", "--version", "1", "--owner", "owner-a")
    assert code == 0
    assert out.strip() == "recipe version 1 is active"

    code, out, _ = _run(capsys, "collect", "--site", "1")
    assert code == 0
    assert len(out.strip().splitlines()) == 1
    assert "results" in out
    assert "seen=5" in out

    code, out, _ = _run(capsys, "pull", "--watch", "1", "--owner", "owner-a")
    assert code == 0
    answer = json.loads(out)
    assert len(answer["vacancies"]) == 4

    # Another owner's watch looks the same as a missing one.
    code, out, err = _run(capsys, "pull", "--watch", "1", "--owner", "owner-b")
    assert (code, out, err.strip()) == (1, "", "error: not found")


def test_reject_a_fresh_proposed_version(cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _site_with_recipe(capsys)
    code, out, _ = _run(capsys, "reject", "--site", "1", "--version", "1", "--owner", "owner-a")
    assert code == 0
    assert "is rejected" in out


def test_unknown_site_or_version_is_not_found(
    cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = _run(capsys, "collect", "--site", "99")
    assert (code, out, err.strip()) == (1, "", "error: not found")
    _site_with_recipe(capsys)
    code, _, err = _run(capsys, "show-sample", "--site", "1", "--version", "7")
    assert (code, err.strip()) == (1, "error: not found")


def test_save_page_refuses_a_path_outside_data_recorded(
    cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[tuple] = []
    cli.setattr(src.cli, "LiveFetcher", lambda *args, **kwargs: calls.append(args))
    _run(capsys, "add-site", "--url", SITE_URL, "--name", "Example Ltd")
    for out in ("/tmp/x.html", str(src.cli.RECORDED_DIR / ".." / "x.html")):
        code, _, err = _run(capsys, "save-page", "--site", "1", "--url", SITE_URL, "--out", out)
        assert code == 1
        assert err.startswith("error: --out must be inside")
    assert calls == []


def test_save_page_writes_inside_data_recorded(
    cli: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    cli.setattr(src.cli, "RECORDED_DIR", tmp_path / "recorded")
    cli.setattr(src.cli, "LiveFetcher", _stand_in)
    _run(capsys, "add-site", "--url", SITE_URL, "--name", "Example Ltd")
    target = tmp_path / "recorded" / "site1" / "list.html"
    url = f"{SITE_URL}?page=1"
    code, out, _ = _run(capsys, "save-page", "--site", "1", "--url", url, "--out", str(target))
    assert code == 0
    assert out.startswith("status 200, text/html, ")
    assert target.read_text(encoding="utf-8") == fixture_fetcher("simple_html").get(url).text


def test_no_command_prints_the_help(capsys: pytest.CaptureFixture[str]) -> None:
    code = main([])
    out = capsys.readouterr().out
    assert code == 2
    for name in (
        "add-site", "add-watch", "load-recipe", "sample", "show-sample", "approve", "reject",
        "collect", "pull", "save-page", "run-worker",
    ):  # fmt: skip
        assert name in out
