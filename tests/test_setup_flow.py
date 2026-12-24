"""The set-up ladder (T-412, SDD 12, 11.2): assess, plain analysis, then the AI under an agreed cost.

Every AI answer comes from tests/fake_ai.py and every page from the hand-written sites in data/fixtures/.
No real AI call, no key, no network: an autouse fixture makes any real AI call or live fetch fail the test.
"""

from collections.abc import Iterator
from decimal import Decimal

import pytest

import src.setup_flow
from src import worker
from src.ai_policy import AiStep
from src.budget_run import RunBudget
from src.cli import main
from src.collect import collect_site
from src.config import reset_settings_cache
from src.db import connection
from src.fetch import RecordedFetcher
from src.models import Recipe, RecipeOrigin, SiteState, TaskKind
from src.recipe_io import parse_recipe
from src.recipes import decide_recipe, get_recipe, save_recipe
from src.setup_flow import NO_PLAIN_RECIPE, run_assessment, run_setup, start_setup
from src.sites import create_site, get_site, set_site_state
from src.tasks import enqueue, get_task, open_task
from tests.fake_ai import FakeAi
from tests.fixture_sites import FIXTURES, fixture_fetcher, fixture_recipe

MODEL = "test-model"
OWNER = "owner-1"
NEEDS_AI_HOST = "work.quillfeather.example.test"
NEEDS_AI_URL = f"https://{NEEDS_AI_HOST}/team"
JOB_URLS = [f"https://{NEEDS_AI_HOST}/p/{number}" for number in range(4101, 4107)]
STRUCTURED_HOST = "careers.structured.example.test"
STRUCTURED_URL = f"https://{STRUCTURED_HOST}/careers"
LOGIN_HOST = "login.example.test"
LOGIN_URL = f"https://{LOGIN_HOST}/jobs"


def _no_real_ai(*args: object, **kwargs: object) -> None:
    raise AssertionError("a test tried to make a real AI call")


class _NoLiveFetcher:
    def __init__(self, *args: object, **kwargs: object) -> None:
        raise AssertionError("a test tried to fetch a live page")


@pytest.fixture(autouse=True)
def priced(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Prices for LLM_MODEL, the default caps, and no way to the real AI or the network."""
    monkeypatch.setenv("LLM_MODEL", MODEL)
    monkeypatch.setenv("LLM_PRICE_INPUT_USD_PER_MTOK", "1.00")
    monkeypatch.setenv("LLM_PRICE_OUTPUT_USD_PER_MTOK", "2.00")
    monkeypatch.setenv("SCRAPER_MIN_DESCRIPTION_CHARS", "200")
    for name in ("LLM_MODEL_STRONG", "LLM_STRONG_PRICE_INPUT_USD_PER_MTOK",
                 "LLM_STRONG_PRICE_OUTPUT_USD_PER_MTOK", "AI_MAX_FETCHES", "AI_MAX_CALLS", "AI_MAX_SECONDS",
                 "AI_CAP_ATTEMPT_USD", "AI_CAP_SITE_MONTH_USD", "AI_CAP_TOTAL_MONTH_USD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(src.setup_flow, "generate_structured", _no_real_ai)
    monkeypatch.setattr(src.setup_flow, "LiveFetcher", _NoLiveFetcher)
    reset_settings_cache()
    yield db
    reset_settings_cache()


def _live_from(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fixture pages stand in for the live fetcher, on the budget the caller gives."""

    def stand_in(site_id: int, allowed_hosts: list[str], budget: RunBudget) -> RecordedFetcher:
        return fixture_fetcher(name, budget)

    monkeypatch.setattr(src.setup_flow, "LiveFetcher", stand_in)


def _needs_ai_site() -> int:
    return create_site(NEEDS_AI_URL, "Example Quillfeather Studio", [])


def _assessed_needs_ai_site() -> int:
    site_id = _needs_ai_site()
    assert run_assessment(site_id, fixture_fetcher("needs_ai"))["recipe_version"] is None
    return site_id


def _submit(recipe: Recipe | None = None) -> AiStep:
    return AiStep(action="submit_recipe", recipe=recipe or fixture_recipe("needs_ai"))


def _wrong_anchor() -> Recipe:
    data = fixture_recipe("needs_ai").model_dump(mode="json", exclude_none=True)
    data["listing"]["anchors"] = [{"css": "section#nowhere"}]
    return parse_recipe(data)


def _attempt(attempt_id: int) -> dict:
    with connection() as conn:
        return conn.execute("SELECT * FROM ai_attempts WHERE id = %s", (attempt_id,)).fetchone()


def _ai_calls() -> int:
    with connection() as conn:
        return conn.execute("SELECT count(*) AS n FROM ai_calls").fetchone()["n"]


def _recorded(recipe_id: int) -> list[dict]:
    with connection() as conn:
        return conn.execute(
            "SELECT url_shown, role FROM recorded_pages WHERE recipe_id = %s ORDER BY id", (recipe_id,)
        ).fetchall()


def _set_up(site_id: int, fake: FakeAi, fetcher: RecordedFetcher | None = None) -> tuple[int, dict]:
    attempt_id, _task_id = start_setup(site_id, OWNER, Decimal("0.50"), None)
    assert get_site(site_id)["state"] == SiteState.SETTING_UP
    return attempt_id, run_setup(attempt_id, fetcher or fixture_fetcher("needs_ai"), generate=fake)


# --- run_assessment ---


def test_assessment_of_a_structured_site_proposes_a_plain_recipe() -> None:
    site_id = create_site(STRUCTURED_URL, "Example Lantern Works", [])

    result = run_assessment(site_id, fixture_fetcher("structured_site"))

    assert result == {"supported": True, "recipe_version": 1, "method": "plain"}
    row = get_recipe(site_id, 1)
    assert row["state"] == "proposed" and row["origin"] == RecipeOrigin.PLAIN
    assert row["sample"] is not None and row["validation"]["passed"] is True
    assert get_site(site_id)["state"] == SiteState.AWAITING_APPROVAL
    assert get_site(site_id)["assessment"]["supported"] is True
    assert _recorded(row["id"])[0] == {"url_shown": STRUCTURED_URL, "role": "list"}
    assert _ai_calls() == 0


def test_assessment_of_the_needs_ai_site_leaves_it_registered() -> None:
    site_id = _needs_ai_site()

    result = run_assessment(site_id, fixture_fetcher("needs_ai"))

    assert result == {"supported": True, "recipe_version": None, "method": None}
    site = get_site(site_id)
    assert site["state"] == SiteState.REGISTERED
    assert site["state_reason"] == NO_PLAIN_RECIPE and "AI set-up" in site["state_reason"]
    assert get_recipe(site_id, 1) is None
    assert _ai_calls() == 0


def test_assessment_of_a_login_page_makes_the_site_unsupported() -> None:
    site_id = create_site(LOGIN_URL, "Example login", [])
    body = (FIXTURES / "assess" / "login.html").read_text(encoding="utf-8")

    result = run_assessment(site_id, RecordedFetcher({LOGIN_URL: ("text/html", body)}))

    assert result["supported"] is False and result["reason"]
    assert get_site(site_id)["state"] == SiteState.UNSUPPORTED


def test_assessment_gives_its_budget_to_a_fetcher_that_has_none() -> None:
    site_id = _needs_ai_site()
    fetcher = fixture_fetcher("needs_ai")

    run_assessment(site_id, fetcher)

    assert isinstance(fetcher.budget, RunBudget) and fetcher.budget.requests >= 1


def test_assessment_does_not_run_on_an_active_site() -> None:
    site_id = _needs_ai_site()
    set_site_state(site_id, SiteState.ACTIVE)

    with pytest.raises(ValueError, match="cannot run in this state"):
        run_assessment(site_id, fixture_fetcher("needs_ai"))
    assert get_site(site_id)["state"] == SiteState.ACTIVE



def test_an_unsupported_site_that_is_now_supported_starts_again_as_registered() -> None:
    site_id = create_site(STRUCTURED_URL, "Example Lantern Works", [])
    set_site_state(site_id, SiteState.UNSUPPORTED, "The page needs a login.")

    result = run_assessment(site_id, fixture_fetcher("structured_site"))

    assert result["recipe_version"] == 1
    assert get_site(site_id)["state"] == SiteState.AWAITING_APPROVAL

# --- start_setup ---


def test_start_setup_refuses_a_cost_above_the_cap() -> None:
    site_id = _assessed_needs_ai_site()

    with pytest.raises(ValueError, match="attempt cap"):
        start_setup(site_id, OWNER, Decimal("0.51"), None)
    assert get_site(site_id)["state"] == SiteState.REGISTERED
    assert open_task(site_id, TaskKind.SETUP) is None


def test_start_setup_refuses_an_active_site() -> None:
    site_id = _assessed_needs_ai_site()
    set_site_state(site_id, SiteState.ACTIVE)

    with pytest.raises(ValueError, match="cannot start in this state"):
        start_setup(site_id, OWNER, Decimal("0.20"), None)


def test_start_setup_refuses_a_site_with_no_assessment() -> None:
    site_id = _needs_ai_site()

    with pytest.raises(ValueError, match="not assessed as supported"):
        start_setup(site_id, OWNER, Decimal("0.20"), None)


def test_a_second_start_setup_while_one_is_open_raises() -> None:
    site_id = _assessed_needs_ai_site()
    start_setup(site_id, OWNER, Decimal("0.20"), None)

    with pytest.raises(ValueError):
        start_setup(site_id, OWNER, Decimal("0.20"), None)


def test_start_setup_with_an_open_setup_task_fails_its_attempt() -> None:
    site_id = _assessed_needs_ai_site()
    enqueue(TaskKind.SETUP, site_id, {"attempt_id": 0})

    with pytest.raises(ValueError, match="already running"):
        start_setup(site_id, OWNER, Decimal("0.20"), None)
    with connection() as conn:
        attempt = conn.execute("SELECT * FROM ai_attempts WHERE site_id = %s", (site_id,)).fetchone()
    assert attempt["state"] == "failed" and attempt["finished_at"] is not None
    assert get_site(site_id)["state"] == SiteState.REGISTERED


# --- run_setup ---


def test_a_set_up_that_finds_the_recipe_proposes_it() -> None:
    site_id = _assessed_needs_ai_site()
    fake = FakeAi([_submit()])

    attempt_id, result = _set_up(site_id, fake)

    assert result == {"attempt_id": attempt_id, "state": "succeeded", "recipe_version": 1}
    row = get_recipe(site_id, 1)
    assert row["state"] == "proposed" and row["origin"] == RecipeOrigin.AI
    assert row["sample"] is not None and len(row["sample"]["jobs"]) == 6
    assert row["validation"]["passed"] is True
    assert get_site(site_id)["state"] == SiteState.AWAITING_APPROVAL

    attempt = _attempt(attempt_id)
    assert attempt["state"] == "succeeded" and attempt["recipe_id"] == row["id"]
    assert attempt["finished_at"] is not None
    report = attempt["report"]
    assert report["stopped_because"] == "recipe_found"
    assert [step["outcome"] for step in report["steps"]] == ["checks_passed"]
    assert Decimal(report["spent_usd"]) > 0
    assert set(report) == {"stopped_because", "budget_cap", "steps", "spent_usd"}


def test_the_recorded_pages_are_the_passing_checks_pages_only() -> None:
    site_id = _assessed_needs_ai_site()

    _attempt_id, _result = _set_up(site_id, FakeAi([_submit()]))

    pages = _recorded(get_recipe(site_id, 1)["id"])
    assert [page["role"] for page in pages] == ["list"] + ["detail"] * 5
    assert [page["url_shown"] for page in pages] == [NEEDS_AI_URL, *JOB_URLS[:5]]


def test_a_fake_that_always_fails_stops_at_the_call_cap() -> None:
    site_id = _assessed_needs_ai_site()

    attempt_id, result = _set_up(site_id, FakeAi([_submit(_wrong_anchor())]))

    assert result == {"attempt_id": attempt_id, "state": "stopped_at_cap", "recipe_version": None}
    attempt = _attempt(attempt_id)
    assert attempt["state"] == "stopped_at_cap" and attempt["recipe_id"] is None
    assert attempt["report"]["stopped_because"] == "max_calls"
    assert len(attempt["report"]["steps"]) == 8
    assert attempt["finished_at"] is not None
    site = get_site(site_id)
    assert site["state"] == SiteState.REGISTERED and "AI set-up stopped" in site["state_reason"]
    assert get_recipe(site_id, 1) is None


def test_a_fake_that_raises_leaves_the_attempt_failed_and_the_site_registered() -> None:
    site_id = _assessed_needs_ai_site()
    attempt_id, _task_id = start_setup(site_id, OWNER, Decimal("0.50"), None)

    with pytest.raises(RuntimeError, match="boom"):
        run_setup(attempt_id, fixture_fetcher("needs_ai"), generate=FakeAi([RuntimeError("boom")]))

    attempt = _attempt(attempt_id)
    assert attempt["state"] == "failed" and attempt["finished_at"] is not None
    assert attempt["report"]["stopped_because"] == "error"
    assert get_site(site_id)["state"] != SiteState.SETTING_UP


def test_a_finished_attempt_does_not_run_again() -> None:
    site_id = _assessed_needs_ai_site()
    attempt_id, _result = _set_up(site_id, FakeAi([_submit()]))

    with pytest.raises(ValueError, match="not a running set-up"):
        run_setup(attempt_id, fixture_fetcher("needs_ai"), generate=FakeAi([_submit()]))
    assert _attempt(attempt_id)["state"] == "succeeded"


def test_an_unreadable_site_page_fails_the_attempt_with_the_reason_code() -> None:
    site_id = _assessed_needs_ai_site()
    fake = FakeAi([_submit()])

    attempt_id, result = _set_up(site_id, fake, RecordedFetcher({}))

    assert result["state"] == "failed"
    attempt = _attempt(attempt_id)
    assert attempt["state"] == "failed"
    assert attempt["report"]["stopped_because"] == "fetch_failed"
    assert attempt["report"]["reason"] == "structure_changed"
    assert fake.prompts == []
    assert get_site(site_id)["state"] == SiteState.REGISTERED


def test_a_page_fetched_twice_does_not_break_the_recorded_pages() -> None:
    site_id = _assessed_needs_ai_site()
    fake = FakeAi([AiStep(action="fetch_page", url=NEEDS_AI_URL), _submit(_wrong_anchor()), _submit()])

    attempt_id, result = _set_up(site_id, fake)

    assert result["state"] == "succeeded"
    outcomes = [step["outcome"] for step in _attempt(attempt_id)["report"]["steps"]]
    assert outcomes == ["fetched", "checks_failed", "checks_passed"]
    pages = _recorded(get_recipe(site_id, 1)["id"])
    urls = [page["url_shown"] for page in pages]
    assert urls == [NEEDS_AI_URL, *JOB_URLS[:5]] and len(set(urls)) == len(urls)


def test_after_approval_the_collection_finds_six_jobs_with_no_ai_call() -> None:
    site_id = _assessed_needs_ai_site()
    _set_up(site_id, FakeAi([_submit()]))
    calls_before = _ai_calls()

    decide_recipe(site_id, 1, True, OWNER)
    collect_site(site_id, fixture_fetcher("needs_ai"))

    with connection() as conn:
        found = conn.execute("SELECT count(*) AS n FROM vacancies WHERE site_id = %s", (site_id,)).fetchone()
    assert found["n"] == 6
    assert _ai_calls() == calls_before


# --- The worker and the commands ---


def test_the_worker_runs_an_assess_and_a_setup_task(monkeypatch: pytest.MonkeyPatch) -> None:
    _live_from("needs_ai", monkeypatch)
    site_id = _needs_ai_site()
    assess_id = enqueue(TaskKind.ASSESS, site_id)

    assert worker.work_once() is True
    task = get_task(assess_id)
    assert task["state"] == "done", task["error"]
    assert task["result"] == {"supported": True, "recipe_version": None, "method": None}

    fake = FakeAi([_submit()])
    monkeypatch.setattr(src.setup_flow, "generate_structured", fake)
    attempt_id, setup_id = start_setup(site_id, OWNER, Decimal("0.50"), None)

    assert worker.work_once() is True
    task = get_task(setup_id)
    assert task["state"] == "done", task["error"]
    assert task["result"] == {"attempt_id": attempt_id, "state": "succeeded", "recipe_version": 1}
    assert len(fake.prompts) == 1
    assert get_site(site_id)["state"] == SiteState.AWAITING_APPROVAL


@pytest.fixture
def contact(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setenv("SCRAPER_CONTACT", "ops@example.test")
    reset_settings_cache()
    _live_from("needs_ai", monkeypatch)
    return monkeypatch


def test_the_assess_command(contact: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    site_id = _needs_ai_site()

    assert main(["assess", "--site", str(site_id)]) == 0

    assert "no recipe without AI" in capsys.readouterr().out
    assert get_site(site_id)["state_reason"] == NO_PLAIN_RECIPE


def test_the_setup_command_runs_the_set_up_now(
    contact: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    site_id = _assessed_needs_ai_site()
    contact.setattr(src.setup_flow, "generate_structured", FakeAi([_submit()]))

    code = main(["setup", "--site", str(site_id), "--owner", OWNER, "--max-cost", "0.30", "--hint", "rows"])

    out = capsys.readouterr().out
    assert code == 0
    assert "succeeded" in out and "spent" in out and "USD" in out
    with connection() as conn:
        attempt = conn.execute("SELECT * FROM ai_attempts WHERE site_id = %s", (site_id,)).fetchone()
        task = conn.execute("SELECT * FROM tasks WHERE kind = 'setup'").fetchone()
    assert attempt["hint"] == "rows" and attempt["max_cost_usd"] == Decimal("0.30")
    assert task["state"] == "done"  # the worker will not run it a second time
    assert open_task(site_id, TaskKind.SETUP) is None


def test_the_setup_command_refuses_a_busy_site(
    contact: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    site_id = _assessed_needs_ai_site()

    with worker.site_lock(site_id) as taken:
        assert taken
        code = main(["setup", "--site", str(site_id), "--owner", OWNER, "--max-cost", "0.30"])

    assert code == 1
    assert "busy" in capsys.readouterr().err
    assert get_site(site_id)["state"] == SiteState.REGISTERED
    assert _ai_calls() == 0


def test_the_setup_command_help_says_it_makes_paid_calls(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["setup", "--help"])
    assert "PAID AI calls" in " ".join(capsys.readouterr().out.split())


def test_a_hand_recipe_site_is_not_set_up_again() -> None:
    site_id = _assessed_needs_ai_site()
    save_recipe(site_id, fixture_recipe("needs_ai"), RecipeOrigin.HAND)

    with pytest.raises(ValueError, match="cannot start in this state"):
        start_setup(site_id, OWNER, Decimal("0.20"), None)


def test_first_pages_include_the_sample_job_page() -> None:
    site_id = _assessed_needs_ai_site()
    with connection() as conn:
        conn.execute(
            "UPDATE sites SET assessment = assessment || jsonb_build_object('sample_job_url', %s::text)"
            " WHERE id = %s",
            (JOB_URLS[0], site_id),
        )
    fetcher = fixture_fetcher("needs_ai")
    fake = FakeAi([_submit()])

    _set_up(site_id, fake, fetcher)

    assert fetcher.requested[:2] == [NEEDS_AI_URL, JOB_URLS[0]]
    assert "Junior Print Production Planner" in fake.prompts[0]

