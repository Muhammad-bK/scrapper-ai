"""The AI set-up loop (SDD 12.4): capped steps, every call budgeted, every answer judged first.

Every AI answer comes from tests/fake_ai.py. No real AI call, no key, no network.
"""

from collections.abc import Iterator
from decimal import Decimal
from typing import Any, Literal

import pytest

from src.ai_policy import AiStep
from src.ai_prompt import INSTRUCTIONS, build_prompt
from src.ai_setup import LoopResult, model_for_call, run_ai_loop
from src.budget import attempt_spent, create_attempt, estimate_usd
from src.budget_run import RunBudget
from src.config import get_settings, reset_settings_cache
from src.db import connection
from src.fetch import Fetcher, FetchResult, RecordedFetcher
from src.llm import LlmError, LlmUsage
from src.models import AttemptKind, Criteria, Recipe
from src.page_store import RecordingFetcher
from src.page_view import build_page_view
from src.recipe_io import parse_recipe
from src.sites import create_site, create_watch, get_site
from src.validate import validate_recipe
from tests.fake_ai import FakeAi
from tests.fixture_sites import fixture_fetcher, fixture_recipe

MODEL = "test-model"
STRONG = "test-model-strong"
SITE_URL = "https://careers.example.test/jobs"
FIRST_PAGE = "https://careers.example.test/jobs?page=1"
JOB_101 = "https://careers.example.test/job/101"
OWNER = "owner-MARKER-7731"


class SpyFetcher:
    """A recorded fetcher that remembers every URL it was asked for."""

    def __init__(self, inner: RecordedFetcher):
        self._inner = inner
        self.asked: list[str] = []

    @property
    def budget(self) -> RunBudget | None:
        return self._inner.budget

    @budget.setter
    def budget(self, value: RunBudget | None) -> None:
        self._inner.budget = value

    def get(self, url: str, accept: Literal["html", "json"] = "html") -> FetchResult:
        self.asked.append(url)
        return self._inner.get(url, accept)


@pytest.fixture
def priced(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Input 1.00 and output 2.00 per million tokens for LLM_MODEL. No strong model."""
    monkeypatch.setenv("LLM_MODEL", MODEL)
    monkeypatch.setenv("LLM_PRICE_INPUT_USD_PER_MTOK", "1.00")
    monkeypatch.setenv("LLM_PRICE_OUTPUT_USD_PER_MTOK", "2.00")
    for name in ("LLM_MODEL_STRONG", "LLM_STRONG_PRICE_INPUT_USD_PER_MTOK",
                 "LLM_STRONG_PRICE_OUTPUT_USD_PER_MTOK", "AI_MAX_FETCHES", "AI_MAX_CALLS", "AI_MAX_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    reset_settings_cache()
    yield db
    reset_settings_cache()


def _set(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)
    reset_settings_cache()


def _site() -> dict:
    site_id = create_site(SITE_URL, "Example careers", [])
    site = get_site(site_id)
    assert site is not None
    return site


def _attempt(site: dict, max_cost: Decimal = Decimal("0.50"), kind: AttemptKind = AttemptKind.SETUP) -> int:
    return create_attempt(site["id"], kind, max_cost, OWNER, None)


def _first_pages() -> list[FetchResult]:
    return [fixture_fetcher("simple_html").get(FIRST_PAGE)]


def _submit(recipe: Recipe | None = None) -> AiStep:
    return AiStep(action="submit_recipe", recipe=recipe or fixture_recipe("simple_html"))


def _fetch(url: str) -> AiStep:
    return AiStep(action="fetch_page", url=url)


def _wrong_anchor() -> Recipe:
    data = fixture_recipe("simple_html").model_dump(mode="json", exclude_none=True)
    data["listing"]["anchors"] = [{"css": "table#nowhere"}]
    return parse_recipe(data)


def _run(site: dict, attempt_id: int, fake: FakeAi, fetcher: Fetcher | None = None,
         **kwargs: Any) -> LoopResult:
    return run_ai_loop(
        attempt_id=attempt_id,
        site=site,
        fetcher=fetcher or fixture_fetcher("simple_html"),
        first_pages=_first_pages(),
        generate=fake,
        **kwargs,
    )


def _calls(attempt_id: int) -> list[dict]:
    with connection() as conn:
        return conn.execute(
            "SELECT * FROM ai_calls WHERE attempt_id = %s ORDER BY id", (attempt_id,)
        ).fetchall()


def _attempt_row(attempt_id: int) -> dict:
    with connection() as conn:
        return conn.execute("SELECT * FROM ai_attempts WHERE id = %s", (attempt_id,)).fetchone()


def _outcomes(result: LoopResult) -> list[str]:
    return [step["outcome"] for step in result.steps]


# --- Model choice ---


def test_model_for_call_switches_after_five_calls_only_when_a_strong_model_is_set(
    priced: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    assert [model_for_call(n, settings) for n in range(1, 9)] == [MODEL] * 8
    _set(monkeypatch, "LLM_MODEL_STRONG", STRONG)
    settings = get_settings()
    assert [model_for_call(n, settings) for n in range(1, 9)] == [MODEL] * 5 + [STRONG] * 3


# --- The happy paths ---


def test_one_call_finds_the_recipe(priced: str) -> None:
    site = _site()
    attempt_id = _attempt(site)
    fake = FakeAi([_submit()])

    result = _run(site, attempt_id, fake)

    assert result.stopped_because == "recipe_found"
    assert result.recipe == fixture_recipe("simple_html")
    assert result.report is not None and result.report.passed
    assert result.budget_cap is None
    assert _outcomes(result) == ["checks_passed"]
    assert result.steps[0]["n"] == 1 and result.steps[0]["model"] == MODEL
    assert result.steps[0]["action"] == "submit_recipe"
    calls = _calls(attempt_id)
    assert len(calls) == 1
    assert calls[0]["status"] == "settled" and calls[0]["purpose"] == "setup"
    assert result.steps[0]["cost_usd"] == str(calls[0]["cost_usd"])
    urls = [url for url, _, _ in result.pages]
    assert len(urls) == 7 and len(set(urls)) == 7
    assert sum("/jobs?page=" in url for url in urls) == 2
    assert sum("/job/" in url for url in urls) == 5
    assert _attempt_row(attempt_id)["calls"] == 1


def test_first_prompt_holds_the_first_page_view(priced: str) -> None:
    site = _site()
    fake = FakeAi([_submit()])
    _run(site, _attempt(site), fake)
    page = _first_pages()[0]
    assert build_page_view(page.text, page.content_type) in fake.prompts[0]


def test_a_repair_records_purpose_repair(priced: str) -> None:
    site = _site()
    attempt_id = _attempt(site, kind=AttemptKind.REPAIR)
    old = fixture_recipe("simple_html").model_dump(mode="json", exclude_none=True)

    result = _run(site, attempt_id, FakeAi([_submit()]), old_recipe=old, failure="no items were found")

    assert result.stopped_because == "recipe_found"
    assert [call["purpose"] for call in _calls(attempt_id)] == ["repair"]


def test_fetch_then_submit(priced: str) -> None:
    site = _site()
    attempt_id = _attempt(site)
    fake = FakeAi([_fetch(JOB_101), _submit()])

    result = _run(site, attempt_id, fake)

    assert result.stopped_because == "recipe_found"
    assert _outcomes(result) == ["fetched", "checks_passed"]
    assert result.steps[0]["url_shown"] == JOB_101
    page = fixture_fetcher("simple_html").get(JOB_101)
    view = build_page_view(page.text, page.content_type)
    assert view not in fake.prompts[0]
    assert view in fake.prompts[1]
    assert _attempt_row(attempt_id)["fetches"] == 1


def test_a_failed_recipe_is_revised(priced: str) -> None:
    site = _site()
    fake = FakeAi([_submit(_wrong_anchor()), _submit()])

    result = _run(site, _attempt(site), fake)

    assert result.stopped_because == "recipe_found"
    assert _outcomes(result) == ["checks_failed", "checks_passed"]
    assert "failed these checks" in fake.prompts[1]
    assert "anchors" in fake.prompts[1].split("Result of your last answer:")[1]
    passing = RecordingFetcher(fixture_fetcher("simple_html"))
    validate_recipe(fixture_recipe("simple_html"), site, passing)
    assert result.pages == passing.pages


# --- The policy code ---


def test_a_refused_fetch_never_reaches_the_fetcher(priced: str) -> None:
    site = _site()
    attempt_id = _attempt(site)
    spy = SpyFetcher(fixture_fetcher("simple_html"))
    fake = FakeAi([_fetch("http://169.254.169.254/"), _submit()])

    result = _run(site, attempt_id, fake, fetcher=spy)

    assert _outcomes(result) == ["refused", "checks_passed"]
    assert result.steps[0]["url_shown"] is None
    assert not any("169.254" in url for url in spy.asked)
    assert "not allowed" in fake.prompts[1]
    assert _attempt_row(attempt_id)["fetches"] == 0
    assert len(_calls(attempt_id)) == 2  # a refusal uses up one AI call


def test_the_fetch_cap_refuses_a_second_fetch(priced: str, monkeypatch: pytest.MonkeyPatch) -> None:
    _set(monkeypatch, "AI_MAX_FETCHES", "1")
    site = _site()
    attempt_id = _attempt(site)
    spy = SpyFetcher(fixture_fetcher("simple_html"))
    fake = FakeAi([_fetch(JOB_101), _fetch("https://careers.example.test/job/102"), _submit()])

    result = _run(site, attempt_id, fake, fetcher=spy)

    assert _outcomes(result) == ["fetched", "refused", "checks_passed"]
    assert "not allowed" in fake.prompts[2]
    assert _attempt_row(attempt_id)["fetches"] == 1
    assert spy.asked[0] == JOB_101
    assert len(_calls(attempt_id)) == 3  # a refusal uses up one AI call


# --- The caps ---


def test_the_call_cap_stops_the_loop(priced: str) -> None:
    site = _site()
    attempt_id = _attempt(site)
    fake = FakeAi([_submit(_wrong_anchor())])

    result = _run(site, attempt_id, fake)

    max_calls = get_settings().ai_max_calls
    assert result.stopped_because == "max_calls"
    assert result.recipe is None and result.pages == []
    assert result.report is not None and not result.report.passed
    assert len(fake.prompts) == max_calls
    assert len(result.steps) == max_calls
    assert len(_calls(attempt_id)) == max_calls
    assert [step["n"] for step in result.steps] == list(range(1, max_calls + 1))


def test_calls_six_to_eight_use_the_strong_model(priced: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MODEL_STRONG", STRONG)
    monkeypatch.setenv("LLM_STRONG_PRICE_INPUT_USD_PER_MTOK", "2.00")
    _set(monkeypatch, "LLM_STRONG_PRICE_OUTPUT_USD_PER_MTOK", "4.00")
    site = _site()
    attempt_id = _attempt(site)
    fake = FakeAi([_submit(_wrong_anchor())])

    result = _run(site, attempt_id, fake)

    assert result.stopped_because == "max_calls"
    assert fake.models == [MODEL] * 5 + [STRONG] * 3
    assert [step["model"] for step in result.steps] == fake.models
    assert [call["model"] for call in _calls(attempt_id)] == fake.models


def test_without_a_strong_model_every_call_uses_llm_model(priced: str) -> None:
    site = _site()
    fake = FakeAi([_submit(_wrong_anchor())])
    _run(site, _attempt(site), fake)
    assert fake.models == [MODEL] * 8


def test_the_time_cap_stops_the_loop(priced: str) -> None:
    site = _site()
    now = [0.0]
    limit = get_settings().ai_max_seconds
    fake = FakeAi([_submit(_wrong_anchor())])

    def slow_ai(*args: Any, **kwargs: Any) -> tuple[AiStep, LlmUsage]:
        answer = fake(*args, **kwargs)
        now[0] += limit + 1
        return answer

    result = run_ai_loop(attempt_id=_attempt(site), site=site, fetcher=fixture_fetcher("simple_html"),
                         first_pages=_first_pages(), generate=slow_ai, clock=lambda: now[0])

    assert result.stopped_because == "time"
    assert len(fake.prompts) == 1
    assert _outcomes(result) == ["checks_failed"]


def test_the_money_cap_stops_before_the_second_call(priced: str) -> None:
    site = _site()
    first_prompt = build_prompt(
        site_url=site["url"],
        allowed_hosts=site["allowed_hosts"],
        page_views=[(page.url, build_page_view(page.text, page.content_type)) for page in _first_pages()],
    )
    # Room for the worst case of the first call. The second call's worst case is no smaller, and the
    # first call's real cost is added to it, so it does not fit.
    max_cost = estimate_usd(MODEL, len(first_prompt), get_settings().ai_max_output_tokens)
    attempt_id = _attempt(site, max_cost=max_cost)
    fake = FakeAi([_submit(_wrong_anchor())])

    result = _run(site, attempt_id, fake)

    assert result.stopped_because == "budget"
    assert result.budget_cap == "attempt"
    assert len(fake.prompts) == 1
    assert len(result.steps) == 1
    assert len(_calls(attempt_id)) == 1


def test_no_price_means_no_call(priced: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_PRICE_INPUT_USD_PER_MTOK")
    monkeypatch.delenv("LLM_PRICE_OUTPUT_USD_PER_MTOK")
    reset_settings_cache()
    site = _site()
    attempt_id = _attempt(site)
    fake = FakeAi([_submit()])

    result = _run(site, attempt_id, fake)

    assert result.stopped_because == "budget"
    assert result.budget_cap == "no_price"
    assert fake.prompts == []
    assert result.steps == []
    assert _calls(attempt_id) == []


# --- Failed AI calls ---


def test_an_unreadable_answer_is_uncertain_and_the_loop_goes_on(priced: str) -> None:
    site = _site()
    attempt_id = _attempt(site)
    fake = FakeAi([LlmError("the answer did not fit the expected shape", sent=True), _submit()])

    result = _run(site, attempt_id, fake)

    assert result.stopped_because == "recipe_found"
    assert _outcomes(result) == ["unreadable", "checks_passed"]
    assert result.steps[0]["action"] == "unreadable"
    calls = _calls(attempt_id)
    assert [call["status"] for call in calls] == ["uncertain", "settled"]
    assert result.steps[0]["cost_usd"] == str(calls[0]["reserved_usd"])
    assert "could not be read" in fake.prompts[1]


def test_an_unreadable_answer_with_usage_is_settled(priced: str) -> None:
    site = _site()
    attempt_id = _attempt(site)
    error = LlmError("the answer did not fit the expected shape", sent=True)
    error.usage = LlmUsage(input_tokens=500, output_tokens=100)
    fake = FakeAi([error, _submit()])

    result = _run(site, attempt_id, fake)

    first = _calls(attempt_id)[0]
    assert first["status"] == "settled"
    assert (first["input_tokens"], first["output_tokens"]) == (500, 100)
    assert result.steps[0]["outcome"] == "unreadable"


def test_a_call_that_was_not_sent_costs_nothing(priced: str) -> None:
    site = _site()
    attempt_id = _attempt(site)
    fake = FakeAi([LlmError("GEMINI_API_KEY is not set", sent=False), _submit()])

    result = _run(site, attempt_id, fake)

    first = _calls(attempt_id)[0]
    assert first["status"] == "failed"
    assert result.steps[0]["outcome"] == "unreadable"
    assert Decimal(result.steps[0]["cost_usd"]) == 0
    assert attempt_spent(attempt_id) == _calls(attempt_id)[1]["cost_usd"]


def test_another_error_from_the_gateway_keeps_counting_and_goes_on(priced: str) -> None:
    site = _site()
    attempt_id = _attempt(site)
    fake = FakeAi([RuntimeError("something unexpected")])

    with pytest.raises(RuntimeError):
        _run(site, attempt_id, fake)

    assert [call["status"] for call in _calls(attempt_id)] == ["uncertain"]


def test_a_failed_fetch_is_reported_and_the_loop_goes_on(priced: str) -> None:
    site = _site()
    attempt_id = _attempt(site)
    fake = FakeAi([_fetch("https://careers.example.test/job/999"), _submit()])

    result = _run(site, attempt_id, fake)

    assert result.stopped_because == "recipe_found"
    assert _outcomes(result) == ["fetch_failed", "checks_passed"]
    assert "could not be fetched (structure_changed)" in fake.prompts[1]
    assert _attempt_row(attempt_id)["fetches"] == 1


# --- Privacy and clean steps ---


def test_no_prompt_holds_an_owner_id_a_token_or_criteria(
    priced: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "KEYMARKER0123456789")
    _set(monkeypatch, "SCRAPER_SERVICE_TOKENS", "TOKENMARKER-aaaa,TOKENMARKER-bbbb")
    site = _site()
    create_watch(site["id"], OWNER, Criteria(role_keywords=["CRITERIAMARKER-role"],
                                             locations=["CRITERIAMARKER-place"]))
    attempt_id = _attempt(site)
    fake = FakeAi([_fetch(JOB_101), _fetch("http://169.254.169.254/"), _submit(_wrong_anchor()),
                   LlmError("bad", sent=True), _submit()])

    result = _run(site, attempt_id, fake, hint="The jobs are in the table.")

    assert result.stopped_because == "recipe_found"
    assert len(fake.prompts) == 5
    for prompt in fake.prompts:
        for marker in ("MARKER", OWNER, "KEYMARKER", "TOKENMARKER", "CRITERIAMARKER"):
            assert marker not in prompt


def test_steps_hold_no_prompt_no_notes_and_no_query_string(priced: str) -> None:
    site = _site()
    second_page = "https://careers.example.test/jobs?page=2"
    noted = AiStep(action="fetch_page", url=second_page, notes="NOTESMARKER: looking at page two")
    fake = FakeAi([noted, _submit(_wrong_anchor()).model_copy(update={"notes": "NOTESMARKER again"}),
                   _submit()])

    result = _run(site, _attempt(site), fake)

    assert _outcomes(result) == ["fetched", "checks_failed", "checks_passed"]
    assert result.steps[0]["url_shown"] == "https://careers.example.test/jobs"
    for step in result.steps:
        assert set(step) == {"n", "model", "action", "url_shown", "outcome", "cost_usd"}
        text = repr(step)
        assert "?" not in text
        assert "NOTESMARKER" not in text
        assert INSTRUCTIONS[:60] not in text
        assert all(value is None or isinstance(value, int | str) for value in step.values())
        for prompt in fake.prompts:
            assert prompt not in text


def _open_transactions() -> int:
    """Other client connections to this test database that are inside a transaction right now.

    Only client backends count: PostgreSQL's own autovacuum workers also open transactions on the
    database now and then, and they are not ours.
    """
    with connection() as conn:
        return conn.execute(
            "SELECT count(*) AS n FROM pg_stat_activity"
            " WHERE datname = current_database() AND pid <> pg_backend_pid() AND xact_start IS NOT NULL"
            " AND backend_type = 'client backend'"
        ).fetchone()["n"]


def test_no_transaction_is_open_during_an_ai_call_or_a_fetch(priced: str) -> None:
    site = _site()
    seen: list[int] = []
    fake = FakeAi([_fetch(JOB_101), _submit()])

    def watching_ai(*args: Any, **kwargs: Any) -> tuple[AiStep, LlmUsage]:
        seen.append(_open_transactions())
        return fake(*args, **kwargs)

    class WatchingFetcher(SpyFetcher):
        def get(self, url: str, accept: Literal["html", "json"] = "html") -> FetchResult:
            seen.append(_open_transactions())
            return super().get(url, accept)

    result = run_ai_loop(attempt_id=_attempt(site), site=site,
                         fetcher=WatchingFetcher(fixture_fetcher("simple_html")),
                         first_pages=_first_pages(), generate=watching_ai)

    assert result.stopped_because == "recipe_found"
    assert len(seen) > 2
    assert set(seen) == {0}
