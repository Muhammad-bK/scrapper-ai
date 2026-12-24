"""AI recipe test (E-06): the script, with invented sites only.

Every page is a hand-written fixture and every AI answer comes from tests/fake_ai.py. An autouse fixture
makes a real AI call or a live fetch fail the test.
"""

import json
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest

import src.setup_flow
from experiments import ai_recipe_test, census
from src.ai_policy import AiStep
from src.budget_run import RunBudget
from src.config import reset_settings_cache
from src.db import connection
from src.fetch import RecordedFetcher
from src.llm import LlmUsage
from src.recipe_io import parse_recipe
from tests.fake_ai import FakeAi
from tests.fixture_sites import FIXTURES, fixture_recipe

FIRST_HOST = "work.quillfeather.example.test"
SECOND_HOST = "work.brambleford.example.test"  # the needs_ai pages again, under another invented name
FIRST_URL = f"https://{FIRST_HOST}/team"
SECOND_URL = f"https://{SECOND_HOST}/team"
STRUCTURED_URL = "https://careers.structured.example.test/careers"
MODEL = "test-model"


class _BigAi(FakeAi):
    """A fake AI that reports many input tokens, so that one call costs a lot."""

    def __call__(self, *args: object, **kwargs: object) -> tuple[AiStep, LlmUsage]:
        step, _usage = super().__call__(*args, **kwargs)
        return step, LlmUsage(input_tokens=5000, output_tokens=200)


def _no_real_ai(*args: object, **kwargs: object) -> None:
    raise AssertionError("a test tried to make a real AI call")


class _NoLiveFetcher:
    def __init__(self, *args: object, **kwargs: object) -> None:
        raise AssertionError("a test tried to fetch a live page")


@pytest.fixture(autouse=True)
def ready(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """A set-up the script accepts, and no way to the real AI or the network."""
    monkeypatch.setattr(census, "name_is_experiment", lambda name: name.startswith("job_scraper_test_"))
    monkeypatch.setenv("SCRAPER_CONTACT", "experiment@example.test")
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.setenv("LLM_MODEL", MODEL)
    monkeypatch.setenv("LLM_PRICE_INPUT_USD_PER_MTOK", "1.00")
    monkeypatch.setenv("LLM_PRICE_OUTPUT_USD_PER_MTOK", "2.00")
    monkeypatch.setenv("AI_CAP_ATTEMPT_USD", "1.00")
    monkeypatch.setenv("SCRAPER_MIN_DESCRIPTION_CHARS", "200")
    for name in ("LLM_MODEL_STRONG", "AI_MAX_FETCHES", "AI_MAX_CALLS", "AI_MAX_SECONDS",
                 "AI_CAP_SITE_MONTH_USD", "AI_CAP_TOTAL_MONTH_USD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(src.setup_flow, "generate_structured", _no_real_ai)
    monkeypatch.setattr(src.setup_flow, "LiveFetcher", _NoLiveFetcher)
    reset_settings_cache()
    yield db
    reset_settings_cache()


def _pages() -> dict[str, tuple[str, str]]:
    pages: dict[str, tuple[str, str]] = {}
    for name in ("needs_ai", "structured_site"):
        for entry in json.loads((FIXTURES / name / "pages.json").read_text(encoding="utf-8")):
            body = (FIXTURES / name / entry["file"]).read_text(encoding="utf-8")
            pages[entry["url"]] = (entry["content_type"], body)
    copies = {
        url.replace(FIRST_HOST, SECOND_HOST): (kind, body.replace(FIRST_HOST, SECOND_HOST))
        for url, (kind, body) in pages.items()
        if FIRST_HOST in url
    }
    return pages | copies


@pytest.fixture
def fixture_web(monkeypatch: pytest.MonkeyPatch) -> None:
    pages = _pages()

    def stand_in(site_id: int, allowed_hosts: list[str], budget: RunBudget) -> RecordedFetcher:
        return RecordedFetcher(pages, budget)

    monkeypatch.setattr(src.setup_flow, "LiveFetcher", stand_in)


def _fake(monkeypatch: pytest.MonkeyPatch, fake: FakeAi) -> FakeAi:
    monkeypatch.setattr(src.setup_flow, "generate_structured", fake)
    return fake


def _submit(host: str = FIRST_HOST) -> AiStep:
    data = fixture_recipe("needs_ai").model_dump(mode="json", exclude_none=True)
    return AiStep(action="submit_recipe", recipe=parse_recipe(json.loads(
        json.dumps(data).replace(FIRST_HOST, host))))


def _wrong_anchor() -> AiStep:
    data = fixture_recipe("needs_ai").model_dump(mode="json", exclude_none=True)
    data["listing"]["anchors"] = [{"css": "section#nowhere"}]
    return AiStep(action="submit_recipe", recipe=parse_recipe(data))


def _run(tmp_path: Path, *urls: str, number: int = 1, confirm: bool = True) -> dict:
    sites = tmp_path / "ai_sites.txt"
    sites.write_text("# invented\n" + "\n".join(urls) + "\n", encoding="utf-8")
    argv = ["--sites", str(sites), "--round", str(number), "--out-dir", str(tmp_path / "output")]
    ai_recipe_test.main(argv + (["--confirm-paid-calls"] if confirm else []))
    return json.loads((tmp_path / "output" / f"ai_test_round{number}.json").read_text(encoding="utf-8"))


def _count(table: str) -> int:
    with connection() as conn:
        return conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


def _nothing_happened(tmp_path: Path) -> None:
    assert _count("sites") == 0 and _count("ai_calls") == 0
    assert not list(tmp_path.glob("output/*"))


def test_score_of_a_hand_made_list() -> None:
    results = [
        {"site": "A", "state": "succeeded", "cost_usd": "0.2500"},
        {"site": "B", "state": "stopped_at_cap", "cost_usd": "0.9000"},
        {"site": "C", "state": "succeeded", "cost_usd": Decimal("0.0500")},
        {"site": "D", "state": "solved_without_ai", "cost_usd": "0"},
    ]

    assert ai_recipe_test.score(results) == {
        "sites_tried": 4,
        "recipes_proposed": 2,
        "cost_per_site": {
            "A": Decimal("0.25"), "B": Decimal("0.9"), "C": Decimal("0.05"), "D": Decimal(0),
        },
        "total_cost_usd": Decimal("1.2"),
        "highest_site_cost_usd": Decimal("0.9"),
    }
    assert ai_recipe_test.score([])["highest_site_cost_usd"] == 0


def test_a_run_over_two_sites_writes_one_entry_per_site(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fixture_web: None
) -> None:
    fake = _fake(monkeypatch, FakeAi([_wrong_anchor(), _submit()]))

    data = _run(tmp_path, FIRST_URL, STRUCTURED_URL)

    first, second = data["results"]
    assert (first["site"], first["state"], first["stopped_because"]) == ("A", "succeeded", "recipe_found")
    assert first["calls"] == 2 and first["fetches"] == 0 and first["recipe_version"] == 1
    assert (first["input_tokens"], first["output_tokens"]) == (2000, 400)
    assert Decimal(first["cost_usd"]) == Decimal("0.0028")
    assert first["failed_checks"] == []  # the last submitted recipe passed
    assert (second["site"], second["state"], second["calls"]) == ("B", "solved_without_ai", 0)
    assert len(fake.prompts) == 2  # no AI call for the site plain analysis solved
    assert data["score"]["sites_tried"] == 2 and data["score"]["recipes_proposed"] == 1
    assert data["stopped_at_limit"] is False
    with connection() as conn:
        tasks = conn.execute("SELECT state FROM tasks WHERE kind = 'setup'").fetchall()
        attempt = conn.execute("SELECT max_cost_usd FROM ai_attempts").fetchone()
    assert [task["state"] for task in tasks] == ["done"]
    assert attempt["max_cost_usd"] == Decimal("1.00")


def test_the_checks_that_failed_last_are_recorded_and_a_second_round_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fixture_web: None
) -> None:
    _fake(monkeypatch, FakeAi([_wrong_anchor()]))

    [entry] = _run(tmp_path, FIRST_URL)["results"]

    assert (entry["state"], entry["stopped_because"], entry["calls"]) == ("stopped_at_cap", "max_calls", 8)
    assert "anchors" in entry["failed_checks"] and entry["recipe_version"] is None

    _fake(monkeypatch, FakeAi([_submit()]))
    [again] = _run(tmp_path, FIRST_URL, number=2)["results"]
    assert again["state"] == "succeeded" and again["recipe_version"] == 1

    # The site now waits for approval; a third round still asks it again.
    [third] = _run(tmp_path, FIRST_URL, number=3)["results"]
    assert third["state"] == "succeeded" and third["recipe_version"] == 2


def test_the_run_stops_when_the_round_limit_is_passed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fixture_web: None
) -> None:
    # High fake prices, and a round limit small enough for one attempt (at most 1 USD) to pass it.
    monkeypatch.setenv("LLM_PRICE_INPUT_USD_PER_MTOK", "100")
    monkeypatch.setenv("LLM_PRICE_OUTPUT_USD_PER_MTOK", "20")
    monkeypatch.setattr(ai_recipe_test, "ROUND_LIMIT_USD", Decimal("0.40"))
    reset_settings_cache()
    fake = _fake(monkeypatch, _BigAi([_submit()]))

    data = _run(tmp_path, FIRST_URL, SECOND_URL)

    assert [entry["site"] for entry in data["results"]] == ["A"]
    assert Decimal(data["results"][0]["cost_usd"]) > Decimal("0.40")
    assert data["stopped_at_limit"] is True and len(fake.prompts) == 1
    assert _count("sites") == 1


def test_an_error_in_set_up_still_records_the_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fixture_web: None
) -> None:
    _fake(monkeypatch, FakeAi([RuntimeError("broken")]))

    with pytest.raises(RuntimeError):
        _run(tmp_path, FIRST_URL)

    data = json.loads((tmp_path / "output" / "ai_test_round1.json").read_text(encoding="utf-8"))
    [entry] = data["results"]
    assert entry["state"] == "failed" and Decimal(entry["cost_usd"]) > 0  # an uncertain call still counts


def test_a_database_not_ending_in_exp_stops_before_any_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(census, "name_is_experiment", lambda name: name.endswith("_exp"))

    with pytest.raises(SystemExit, match="_exp"):
        _run(tmp_path, FIRST_URL)
    _nothing_happened(tmp_path)


def test_without_the_confirmation_flag_nothing_starts(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="--confirm-paid-calls"):
        _run(tmp_path, FIRST_URL, confirm=False)
    _nothing_happened(tmp_path)


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("SCRAPER_CONTACT", "", "SCRAPER_CONTACT"),
        ("GEMINI_API_KEY", "", "GEMINI_API_KEY"),
        ("LLM_PRICE_INPUT_USD_PER_MTOK", "", "price"),
        ("LLM_MODEL_STRONG", "unpriced-model", "price"),
        ("AI_CAP_ATTEMPT_USD", "0.50", "AI_CAP_ATTEMPT_USD"),
    ],
)
def test_a_missing_setting_stops_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, value: str, message: str
) -> None:
    monkeypatch.setenv(name, value)
    reset_settings_cache()

    with pytest.raises(SystemExit, match=message):
        _run(tmp_path, FIRST_URL)
    _nothing_happened(tmp_path)


def test_a_bad_line_in_the_list_stops_the_run(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="bad or repeated"):
        _run(tmp_path, FIRST_URL, "not a web address")
    _nothing_happened(tmp_path)


def test_a_round_is_not_overwritten_and_keeps_its_site_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fixture_web: None
) -> None:
    _run(tmp_path, STRUCTURED_URL)

    with pytest.raises(SystemExit, match="not overwritten"):
        _run(tmp_path, STRUCTURED_URL)
    with pytest.raises(SystemExit, match="different site list"):
        _run(tmp_path, FIRST_URL, number=2)
