"""Repair (T-602, SDD 14; REP-1, REP-2, REP-3): set-up started again when a live recipe stopped working.

Every AI answer comes from tests/fake_ai.py and every page from the hand-written sites in data/fixtures/.
No real AI call, no key, no network: an autouse fixture makes any real AI call or live fetch fail the test.
The `needs_ai` site is set up and collected once; then it is redesigned as `changed_site`.
"""

from collections.abc import Iterator
from decimal import Decimal

import pytest

import src.repair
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
from src.recipe_io import load_recipe_file
from src.recipes import decide_recipe, get_active_recipe, get_recipe, save_recipe
from src.repair import continuity_check, failure_evidence, run_repair, start_repair
from src.runs import get_run
from src.setup_flow import run_assessment, run_setup, start_setup
from src.sites import create_site, get_site, set_site_state
from src.tasks import complete, get_task, open_task
from src.vacancies import known_vacancies
from tests.fake_ai import FakeAi
from tests.fixture_sites import FIXTURES, fixture_fetcher, fixture_recipe

MODEL = "test-model"
OWNER = "owner-1"
HOST = "work.quillfeather.example.test"
URL = f"https://{HOST}/team"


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
    monkeypatch.setattr(src.repair, "generate_structured", _no_real_ai)
    monkeypatch.setattr(src.setup_flow, "LiveFetcher", _NoLiveFetcher)
    reset_settings_cache()
    yield db
    reset_settings_cache()


def _changed_recipe(name: str) -> Recipe:
    return load_recipe_file(FIXTURES / "changed_site" / f"{name}.yaml")


def _submit(recipe: Recipe) -> AiStep:
    return AiStep(action="submit_recipe", recipe=recipe)


def _live_site() -> int:
    """The needs_ai site, set up by the AI, approved, and collected once: six open vacancies."""
    site_id = create_site(URL, "Example Quillfeather Studio", [])
    assert run_assessment(site_id, fixture_fetcher("needs_ai"))["recipe_version"] is None
    attempt_id, setup_task = start_setup(site_id, OWNER, Decimal("0.50"), None)
    fake = FakeAi([_submit(fixture_recipe("needs_ai"))])
    result = run_setup(attempt_id, fixture_fetcher("needs_ai"), generate=fake)
    assert result["recipe_version"] == 1
    complete(setup_task, result)  # run here, so the worker has nothing left to run for the set-up
    decide_recipe(site_id, 1, True, OWNER)
    run = get_run(collect_site(site_id, fixture_fetcher("needs_ai")))
    assert run["outcome"] == "results" and run["new_count"] == 6
    return site_id


@pytest.fixture
def site_id() -> int:
    return _live_site()


@pytest.fixture
def broken_site(site_id: int) -> int:
    """The live site after its redesign: one collection with the old recipe has failed."""
    run = get_run(collect_site(site_id, fixture_fetcher("changed_site")))
    assert run["outcome"] == "total_failure" and run["reason"] == "structure_changed"
    return site_id


def _repair(site_id: int, fake: FakeAi) -> tuple[int, dict]:
    attempt_id, _task_id = start_repair(site_id, OWNER, Decimal("0.50"), None)
    return attempt_id, run_repair(attempt_id, fixture_fetcher("changed_site"), generate=fake)


def _attempt(attempt_id: int) -> dict:
    with connection() as conn:
        return conn.execute("SELECT * FROM ai_attempts WHERE id = %s", (attempt_id,)).fetchone()


def _jobs(count: int, first: int = 4101) -> list[dict[str, str]]:
    return [
        {"title": f"Invented role {n}", "url": f"https://{HOST}/p/{n}", "posting_id": str(n)}
        for n in range(first, first + count)
    ]


def _known(keys: list[str], status: str = "open") -> dict[str, dict]:
    return {key: {"status": status} for key in keys}


# --- failure_evidence ---


def test_a_collection_on_the_changed_site_fails_and_the_evidence_names_the_reason(broken_site: int) -> None:
    evidence = failure_evidence(broken_site)

    assert "structure_changed" in evidence and "total_failure" in evidence
    assert len(evidence) <= 500
    for page_text in ("Junior Print Production Planner", "Quillfeather", "role-card", "Bremen", "<"):
        assert page_text not in evidence


def test_failure_evidence_with_no_collection() -> None:
    site_id = create_site(URL, "Example Quillfeather Studio", [])
    assert "No collection" in failure_evidence(site_id)


def test_failure_evidence_is_cut_at_500_characters(site_id: int) -> None:
    with connection() as conn:
        conn.execute("UPDATE runs SET detail = %s WHERE site_id = %s", ("x " * 800, site_id))
    assert len(failure_evidence(site_id)) == 500


# --- continuity_check ---


def test_continuity_passes_when_every_key_is_known() -> None:
    check = continuity_check(_jobs(6), _known([f"id:{n}" for n in range(4101, 4107)]))
    assert check.name == "continuity" and check.passed and not check.detail.startswith("skipped")


def test_continuity_fails_when_no_key_is_known() -> None:
    check = continuity_check(_jobs(6, first=9001), _known([f"id:{n}" for n in range(4101, 4107)]))
    assert check.name == "continuity" and not check.passed


def test_continuity_passes_when_half_the_keys_are_known() -> None:
    jobs = _jobs(3) + _jobs(3, first=9001)
    check = continuity_check(jobs, _known([f"id:{n}" for n in range(4101, 4107)]))
    assert check.passed and not check.detail.startswith("skipped")


def test_continuity_is_skipped_with_four_jobs() -> None:
    check = continuity_check(_jobs(4, first=9001), _known([f"id:{n}" for n in range(4101, 4107)]))
    assert check.passed and check.detail == "skipped: too few jobs to compare"


def test_continuity_is_skipped_with_three_known_open_vacancies() -> None:
    known = _known(["id:4101", "id:4102", "id:4103"]) | _known(["id:4104", "id:4105", "id:4106"], "closed")
    check = continuity_check(_jobs(6, first=9001), known)
    assert check.passed and check.detail == "skipped: too few jobs to compare"


def test_continuity_uses_the_stored_keys(site_id: int) -> None:
    known = known_vacancies(site_id)
    assert continuity_check(_jobs(6), known).passed
    assert not continuity_check(_jobs(6, first=9001), known).passed


# --- start_repair ---


def test_start_repair_needs_an_active_recipe() -> None:
    site_id = create_site(URL, "Example Quillfeather Studio", [])
    set_site_state(site_id, SiteState.ACTIVE)

    with pytest.raises(ValueError, match="repair needs a site with a live recipe"):
        start_repair(site_id, OWNER, Decimal("0.20"), None)
    assert open_task(site_id, TaskKind.REPAIR) is None


def test_start_repair_needs_an_active_or_failing_site(site_id: int) -> None:
    set_site_state(site_id, SiteState.PAUSED)

    with pytest.raises(ValueError, match="repair needs a site with a live recipe"):
        start_repair(site_id, OWNER, Decimal("0.20"), None)


def test_start_repair_refuses_a_cost_above_the_cap(site_id: int) -> None:
    with pytest.raises(ValueError, match="attempt cap"):
        start_repair(site_id, OWNER, Decimal("0.51"), None)
    assert open_task(site_id, TaskKind.REPAIR) is None


def test_start_repair_leaves_the_site_and_its_recipe_alone(broken_site: int) -> None:
    before = get_site(broken_site)

    attempt_id, task_id = start_repair(broken_site, OWNER, Decimal("0.20"), "rows moved")

    after = get_site(broken_site)
    assert (after["state"], after["state_reason"]) == (before["state"], before["state_reason"])
    assert get_active_recipe(broken_site)["version"] == 1
    assert get_task(task_id)["payload"] == {"attempt_id": attempt_id}
    attempt = _attempt(attempt_id)
    assert attempt["kind"] == "repair" and attempt["state"] == "running" and attempt["hint"] == "rows moved"


def test_start_repair_works_on_a_site_that_needs_attention(broken_site: int) -> None:
    set_site_state(broken_site, SiteState.NEEDS_ATTENTION, "Three collections in a row failed.")

    start_repair(broken_site, OWNER, Decimal("0.20"), None)

    assert get_site(broken_site)["state"] == SiteState.NEEDS_ATTENTION


def test_a_second_start_repair_while_one_is_open_raises(broken_site: int) -> None:
    start_repair(broken_site, OWNER, Decimal("0.20"), None)

    with pytest.raises(ValueError, match="a repair is already running for this site"):
        start_repair(broken_site, OWNER, Decimal("0.20"), None)
    with connection() as conn:
        states = [row["state"] for row in conn.execute(
            "SELECT state FROM ai_attempts WHERE kind = 'repair' ORDER BY id").fetchall()]
    assert states == ["running", "failed"]


# --- run_repair ---


def test_a_repair_that_finds_the_new_recipe_proposes_it(broken_site: int) -> None:
    state_before = get_site(broken_site)["state"]
    fake = FakeAi([_submit(_changed_recipe("recipe_new"))])

    attempt_id, result = _repair(broken_site, fake)

    assert result == {"attempt_id": attempt_id, "state": "succeeded", "recipe_version": 2, "method": "ai"}
    new = get_recipe(broken_site, 2)
    assert new["state"] == "proposed" and new["origin"] == RecipeOrigin.AI
    assert new["validation"]["passed"] is True
    assert new["validation"]["checks"][-1]["name"] == "continuity"
    assert new["validation"]["checks"][-1]["passed"] is True
    assert len(new["sample"]["jobs"]) == 6
    assert get_recipe(broken_site, 1)["state"] == "active"
    assert get_site(broken_site)["state"] == state_before
    attempt = _attempt(attempt_id)
    assert attempt["state"] == "succeeded" and attempt["recipe_id"] == new["id"]
    assert attempt["report"]["stopped_because"] == "recipe_found"
    with connection() as conn:
        purposes = {row["purpose"] for row in conn.execute(
            "SELECT purpose FROM ai_calls WHERE attempt_id = %s", (attempt_id,)).fetchall()}
    assert purposes == {"repair"}


def test_the_first_prompt_holds_the_old_recipe_and_the_failure(broken_site: int) -> None:
    fake = FakeAi([_submit(_changed_recipe("recipe_new"))])

    _repair(broken_site, fake)

    first = fake.prompts[0]
    assert "Recipe that used to work" in first and "section#vacancies" in first and "article.vac" in first
    assert failure_evidence(broken_site) in first and "structure_changed" in first
    assert OWNER not in first


def test_a_recipe_with_other_keys_hears_about_continuity_and_can_revise(broken_site: int) -> None:
    fake = FakeAi([_submit(_changed_recipe("recipe_wrong_keys")), _submit(_changed_recipe("recipe_new"))])

    attempt_id, result = _repair(broken_site, fake)

    assert len(fake.prompts) == 2
    assert "continuity" in fake.prompts[1] and "continuity" not in fake.prompts[0]
    assert result["state"] == "succeeded" and result["recipe_version"] == 2
    outcomes = [step["outcome"] for step in _attempt(attempt_id)["report"]["steps"]]
    assert outcomes == ["checks_failed", "checks_passed"]
    assert get_recipe(broken_site, 2)["body"]["listing"]["fields"][3]["regex"] == "/p/(\\d+)"


def test_a_recipe_that_always_changes_the_keys_stops_at_the_cap(broken_site: int) -> None:
    state_before = get_site(broken_site)["state"]

    attempt_id, result = _repair(broken_site, FakeAi([_submit(_changed_recipe("recipe_wrong_keys"))]))

    assert result == {
        "attempt_id": attempt_id, "state": "stopped_at_cap", "recipe_version": None, "method": None,
    }
    attempt = _attempt(attempt_id)
    assert attempt["state"] == "stopped_at_cap" and attempt["recipe_id"] is None
    assert attempt["report"]["stopped_because"] == "max_calls"
    assert get_recipe(broken_site, 2) is None
    assert get_recipe(broken_site, 1)["state"] == "active"
    assert get_site(broken_site)["state"] == state_before


def test_after_approval_the_new_recipe_collects_the_same_vacancies(broken_site: int) -> None:
    _repair(broken_site, FakeAi([_submit(_changed_recipe("recipe_new"))]))

    decide_recipe(broken_site, 2, True, OWNER)
    run = get_run(collect_site(broken_site, fixture_fetcher("changed_site")))

    assert get_recipe(broken_site, 1)["state"] == "superseded"
    assert get_recipe(broken_site, 2)["state"] == "active"
    assert get_site(broken_site)["state"] == SiteState.ACTIVE
    assert run["outcome"] == "results" and run["recipe_id"] == get_recipe(broken_site, 2)["id"]
    assert run["seen_count"] == 6 and run["new_count"] == 0
    with connection() as conn:
        rows = conn.execute("SELECT status FROM vacancies WHERE site_id = %s", (broken_site,)).fetchall()
    assert [row["status"] for row in rows] == ["open"] * 6


def test_while_the_repair_waits_collection_still_uses_version_1(broken_site: int) -> None:
    _repair(broken_site, FakeAi([_submit(_changed_recipe("recipe_new"))]))

    run = get_run(collect_site(broken_site, fixture_fetcher("changed_site")))

    assert run["recipe_id"] == get_recipe(broken_site, 1)["id"]
    assert run["reason"] == "structure_changed"
    assert get_recipe(broken_site, 2)["state"] == "proposed"


def test_an_unreadable_site_page_fails_the_attempt(broken_site: int) -> None:
    fake = FakeAi([_submit(_changed_recipe("recipe_new"))])
    attempt_id, _task_id = start_repair(broken_site, OWNER, Decimal("0.50"), None)

    result = run_repair(attempt_id, RecordedFetcher({}), generate=fake)

    assert result["state"] == "failed"
    attempt = _attempt(attempt_id)
    assert attempt["state"] == "failed" and attempt["report"]["stopped_because"] == "fetch_failed"
    assert fake.prompts == []
    assert get_recipe(broken_site, 1)["state"] == "active"


def test_a_fake_that_raises_leaves_the_attempt_failed(broken_site: int) -> None:
    attempt_id, _task_id = start_repair(broken_site, OWNER, Decimal("0.50"), None)

    with pytest.raises(RuntimeError, match="boom"):
        run_repair(attempt_id, fixture_fetcher("changed_site"), generate=FakeAi([RuntimeError("boom")]))

    attempt = _attempt(attempt_id)
    assert attempt["state"] == "failed" and attempt["report"]["stopped_because"] == "error"
    assert get_recipe(broken_site, 1)["state"] == "active"


def test_a_finished_repair_does_not_run_again(broken_site: int) -> None:
    attempt_id, _result = _repair(broken_site, FakeAi([_submit(_changed_recipe("recipe_new"))]))

    with pytest.raises(ValueError, match="not a running repair"):
        run_repair(attempt_id, fixture_fetcher("changed_site"), 
                   generate=FakeAi([_submit(_changed_recipe("recipe_new"))]))


def test_a_plain_recipe_that_keeps_the_keys_needs_no_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    """A site the plain analysis can read: its plain recipe passes continuity, so the AI is never asked."""
    host = "careers.structured.example.test"
    site_id = create_site(f"https://{host}/careers", "Example Lantern Works", [])
    assert run_assessment(site_id, fixture_fetcher("structured_site"))["method"] == "plain"
    decide_recipe(site_id, 1, True, OWNER)
    collect_site(site_id, fixture_fetcher("structured_site"))
    fake = FakeAi([_submit(_changed_recipe("recipe_new"))])

    attempt_id, _task_id = start_repair(site_id, OWNER, Decimal("0.50"), None)
    result = run_repair(attempt_id, fixture_fetcher("structured_site"), generate=fake)

    assert result["state"] == "succeeded" and result["method"] == "plain"
    assert fake.prompts == []
    assert get_recipe(site_id, 2)["origin"] == RecipeOrigin.PLAIN
    assert get_recipe(site_id, 1)["state"] == "active"
    assert _attempt(attempt_id)["report"]["stopped_because"] == "plain_recipe_found"


# --- The worker and the command ---


def _live_from(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def stand_in(site_id: int, allowed_hosts: list[str], budget: RunBudget) -> RecordedFetcher:
        return fixture_fetcher(name, budget)

    monkeypatch.setattr(src.setup_flow, "LiveFetcher", stand_in)


def test_the_worker_runs_a_repair_task(broken_site: int, monkeypatch: pytest.MonkeyPatch) -> None:
    _live_from("changed_site", monkeypatch)
    fake = FakeAi([_submit(_changed_recipe("recipe_new"))])
    monkeypatch.setattr(src.repair, "generate_structured", fake)
    attempt_id, task_id = start_repair(broken_site, OWNER, Decimal("0.50"), None)

    assert worker.work_once() is True

    task = get_task(task_id)
    assert task["state"] == "done", task["error"]
    assert task["result"] == {
        "attempt_id": attempt_id, "state": "succeeded", "recipe_version": 2, "method": "ai",
    }
    assert len(fake.prompts) == 1


@pytest.fixture
def contact(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setenv("SCRAPER_CONTACT", "ops@example.test")
    reset_settings_cache()
    _live_from("changed_site", monkeypatch)
    return monkeypatch


def test_the_repair_command_runs_the_repair_now(
    broken_site: int, contact: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    contact.setattr(src.repair, "generate_structured", FakeAi([_submit(_changed_recipe("recipe_new"))]))

    code = main(
        ["repair", "--site", str(broken_site), "--owner", OWNER, "--max-cost", "0.30", "--hint", "new"]
    )

    out = capsys.readouterr().out
    assert code == 0
    assert "succeeded" in out and "spent" in out and "recipe version 2" in out
    with connection() as conn:
        attempt = conn.execute("SELECT * FROM ai_attempts WHERE kind = 'repair'").fetchone()
        task = conn.execute("SELECT * FROM tasks WHERE kind = 'repair'").fetchone()
    assert attempt["hint"] == "new" and attempt["max_cost_usd"] == Decimal("0.30")
    assert task["state"] == "done"
    assert get_recipe(broken_site, 1)["state"] == "active"


def test_the_repair_command_refuses_a_busy_site(
    broken_site: int, contact: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with worker.site_lock(broken_site) as taken:
        assert taken
        code = main(["repair", "--site", str(broken_site), "--owner", OWNER, "--max-cost", "0.30"])

    assert code == 1
    assert "busy" in capsys.readouterr().err
    with connection() as conn:
        attempts = conn.execute("SELECT count(*) AS n FROM ai_attempts WHERE kind = 'repair'").fetchone()
    assert attempts["n"] == 0


def test_the_repair_command_help_says_it_makes_paid_calls(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["repair", "--help"])
    assert "PAID AI calls" in " ".join(capsys.readouterr().out.split())


def test_a_hand_recipe_site_can_be_repaired() -> None:
    site_id = create_site(URL, "Example Quillfeather Studio", [])
    save_recipe(site_id, fixture_recipe("needs_ai"), RecipeOrigin.HAND)
    decide_recipe(site_id, 1, True, OWNER)

    attempt_id, _task_id = start_repair(site_id, OWNER, Decimal("0.20"), None)

    assert _attempt(attempt_id)["state"] == "running"
