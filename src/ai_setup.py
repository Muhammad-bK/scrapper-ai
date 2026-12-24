"""The AI set-up loop (SDD 12.4; SET-5, SET-7, SET-9, SET-10, SEC-10, SEC-12).

The loop is plain Python. The AI only answers questions; plain code decides what happens:

- every call is reserved in the budget first (`src/budget.py`) and settled or marked failed afterwards,
- every answer is judged by the policy code (`src/ai_policy.py`) before anything is done with it,
- every page the AI asks for goes through the normal fetcher and its limits,
- the prompt is built only from the site's URL, its allowed hosts, page views, the last check report,
  the hint and, for a repair, the old recipe and what went wrong. Never a key, token, owner id or
  criteria.

No database transaction is open while the AI answers or a page is fetched: each database step opens
and closes its own connection.
"""

import time
from collections.abc import Callable
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from src.ai_policy import AiStep, check_step
from src.ai_prompt import build_prompt
from src.budget import BudgetRefused, mark_failed, reserve, settle
from src.config import Settings, get_settings
from src.db import connection
from src.fetch import Fetcher, FetchError, FetchResult
from src.llm import LlmError, generate_structured
from src.logsafe import scrub
from src.models import Recipe
from src.page_store import RecordingFetcher, url_shown
from src.page_view import build_page_view
from src.validate import ValidationReport, failed_checks_text, validate_recipe

CHEAP_CALLS = 5  # calls 1 to 5 use LLM_MODEL (SDD 12.4)

UNREADABLE = "Your last answer could not be read. Answer with one JSON object in the required shape."
NOT_ALLOWED = "That was not allowed, because: "
CHECKS_FAILED = "The recipe failed these checks:\n"

StopReason = Literal["recipe_found", "max_calls", "time", "budget"]
Outcome = Literal["fetched", "fetch_failed", "refused", "checks_failed", "checks_passed", "unreadable"]


class LoopResult(BaseModel):
    recipe: Recipe | None
    report: ValidationReport | None
    stopped_because: StopReason
    budget_cap: str | None  # which cap refused, when stopped_because == "budget"
    steps: list[dict]  # one entry per AI call
    pages: list[tuple[str, str, str]] = []  # the pages the passing checks read; empty when none passed


def model_for_call(call_number: int, settings: Settings) -> str:
    """Calls 1 to 5 use LLM_MODEL. Later calls use LLM_MODEL_STRONG when it is set."""
    if call_number > CHEAP_CALLS and settings.llm_model_strong:
        return settings.llm_model_strong
    return settings.llm_model


def _call_cost(call_id: int) -> Decimal:
    """What one finished call counts for: real cost when settled, nothing when failed, else reserved."""
    with connection() as conn:
        row = conn.execute(
            "SELECT status, reserved_usd, cost_usd FROM ai_calls WHERE id = %s", (call_id,)
        ).fetchone()
    if row["status"] == "settled":
        return Decimal(row["cost_usd"])
    if row["status"] == "failed":
        return Decimal(0)
    return Decimal(row["reserved_usd"])


def _count_fetch(attempt_id: int) -> None:
    with connection() as conn:
        conn.execute("UPDATE ai_attempts SET fetches = fetches + 1 WHERE id = %s", (attempt_id,))


def _view(page: FetchResult) -> tuple[str, str]:
    return page.url, build_page_view(page.text, page.content_type)


def _step(n: int, model: str, action: str, outcome: Outcome, cost: Decimal, url: str | None) -> dict:
    """One clean step: no prompt, no answer text, no notes, and the URL without its query string."""
    return {
        "n": n,
        "model": scrub(model),
        "action": scrub(action),
        "url_shown": scrub(url_shown(url)) if url is not None else None,
        "outcome": scrub(outcome),
        "cost_usd": scrub(str(cost)),
    }


def _ask(generate: Callable, prompt: str, model: str, call_id: int,
         max_output_tokens: int) -> AiStep | None:
    """One AI call, settled or marked failed in the budget. None when the answer could not be read."""
    try:
        step, usage = generate(prompt, AiStep, model=model, max_output_tokens=max_output_tokens)
    except LlmError as error:
        if not error.sent:
            mark_failed(call_id, False)
        elif error.usage is not None:
            settle(call_id, error.usage.input_tokens, error.usage.output_tokens)
        else:
            mark_failed(call_id, None)
        return None
    except BaseException:
        # Not an AI failure the loop knows. The call may have been sent: it keeps counting, then the
        # error goes on.
        mark_failed(call_id, None)
        raise
    settle(call_id, usage.input_tokens, usage.output_tokens)
    if not isinstance(step, AiStep):
        raise TypeError("the AI gateway returned an object of the wrong type")
    return step


def run_ai_loop(*, attempt_id: int, site: dict, fetcher: Fetcher,
                first_pages: list[FetchResult],
                hint: str | None = None,
                old_recipe: dict | None = None, failure: str | None = None,
                generate: Callable = generate_structured, validate: Callable = validate_recipe,
                clock: Callable[[], float] = time.monotonic) -> LoopResult:
    """Ask the AI, step by step and within every cap, for a recipe that passes the checks."""
    settings = get_settings()
    site_url: str = site["url"]
    allowed_hosts: list[str] = list(site["allowed_hosts"])
    purpose = "repair" if old_recipe is not None else "setup"
    start = clock()

    views = [_view(page) for page in first_pages]
    last_report: str | None = None
    report: ValidationReport | None = None
    steps: list[dict] = []
    fetches = 0
    call_number = 0

    def stop(because: StopReason, cap: str | None = None, recipe: Recipe | None = None,
             pages: list[tuple[str, str, str]] | None = None) -> LoopResult:
        return LoopResult(recipe=recipe, report=report, stopped_because=because, budget_cap=cap,
                          steps=steps, pages=pages or [])

    while True:
        if call_number >= settings.ai_max_calls:
            return stop("max_calls")
        if clock() - start > settings.ai_max_seconds:
            return stop("time")

        call_number += 1
        model = model_for_call(call_number, settings)
        prompt = build_prompt(site_url=site_url, allowed_hosts=allowed_hosts, page_views=views,
                              last_report=last_report, hint=hint, old_recipe=old_recipe, failure=failure)
        try:
            call_id = reserve(attempt_id, model, len(prompt), settings.ai_max_output_tokens, purpose=purpose)
        except BudgetRefused as refused:
            return stop("budget", cap=refused.cap)

        step = _ask(generate, prompt, model, call_id, settings.ai_max_output_tokens)
        cost = _call_cost(call_id)
        if step is None:
            steps.append(_step(call_number, model, "unreadable", "unreadable", cost, None))
            last_report = UNREADABLE
            continue

        verdict = check_step(step, allowed_hosts, fetches, settings.ai_max_fetches)
        if not verdict.allowed:
            steps.append(_step(call_number, model, step.action, "refused", cost, None))
            last_report = NOT_ALLOWED + (verdict.reason or "")
            continue

        if step.action == "fetch_page":
            url = step.url or ""
            fetches += 1
            _count_fetch(attempt_id)
            try:
                page = fetcher.get(url)
            except FetchError as error:
                steps.append(_step(call_number, model, step.action, "fetch_failed", cost, url))
                last_report = f"That page could not be fetched ({error.reason.value})."
                continue
            views.append(_view(page))
            steps.append(_step(call_number, model, step.action, "fetched", cost, url))
            last_report = None
            continue

        recipe = step.recipe
        if recipe is None:  # check_step refuses this already; plain code still never trusts it
            raise ValueError("submit_recipe without a recipe passed the policy check")
        recording = RecordingFetcher(fetcher)
        report = validate(recipe, site, recording)
        if report.passed:
            steps.append(_step(call_number, model, step.action, "checks_passed", cost, None))
            return stop("recipe_found", recipe=recipe, pages=list(recording.pages))
        steps.append(_step(call_number, model, step.action, "checks_failed", cost, None))
        last_report = CHECKS_FAILED + failed_checks_text(report)
