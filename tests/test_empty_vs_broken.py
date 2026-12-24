"""A broken page is never reported as "healthy, no jobs today" (E-04, COL-3, COL-4, SDD 8.2)."""

from typing import Literal, NamedTuple

import pytest

from src.budget_run import RunBudget
from src.engine import list_pass
from src.fetch import Fetcher, FetchError, FetchResult, RecordedFetcher, _status_reason
from src.models import Outcome, Reason, Recipe
from src.recipe_io import load_recipe_file
from src.runs import RunDecision, decide_outcome
from tests.fixture_sites import FIXTURES

FOLDER = FIXTURES / "empty_vs_broken"


class Case(NamedTuple):
    number: int
    page: str | int  # a page file, or the HTTP status of a failed request
    outcome: Outcome
    reason: Reason
    complete: bool
    recipe: str = "recipe.yaml"
    previous_complete_seen: int | None = None


def broken(number: int, page: str | int, reason: Reason = Reason.STRUCTURE_CHANGED, **kwargs) -> Case:
    return Case(number, page, Outcome.TOTAL_FAILURE, reason, False, **kwargs)


JSON = "recipe_json.yaml"

CASES = [
    Case(1, "case_01_results.html", Outcome.RESULTS, Reason.NONE, True),
    Case(2, "case_02_truly_empty.html", Outcome.SUCCESSFUL_EMPTY, Reason.NONE, True),
    broken(3, "case_03_layout_changed.html"),
    broken(4, "case_04_error_page.html"),
    broken(5, "case_05_maintenance.html"),
    broken(6, "case_06_login_wall.html"),
    broken(7, "case_07_bot_check.html"),
    broken(8, "case_08_home_page.html"),
    broken(9, "case_09_empty_body.html"),
    broken(10, "case_10_half_page.html"),
    broken(11, "case_11_rows_renamed.html"),
    broken(12, "case_12_rows_without_links.html"),
    broken(13, 404),
    broken(14, 500, Reason.SITE_ERROR),
    Case(15, 401, Outcome.AUTHENTICATION_ERROR, Reason.BLOCKED, False),
    broken(16, 403, Reason.BLOCKED),
    broken(17, 429, Reason.RATE_LIMITED),
    broken(18, "case_18_json_error.json", recipe=JSON),
    Case(19, "case_19_json_empty.json", Outcome.SUCCESSFUL_EMPTY, Reason.NONE, True, recipe=JSON),
    Case(
        20,
        "case_20_fewer_than_half.html",
        Outcome.PARTIAL_COVERAGE,
        Reason.VALIDATION_FAILED,
        False,
        previous_complete_seen=20,
    ),
]


class StatusFetcher:
    """Every request fails as the real fetcher fails on this status."""

    def __init__(self, status: int):
        self.status = status
        self.budget: RunBudget | None = None

    def get(self, url: str, accept: Literal["html", "json"] = "html") -> FetchResult:
        raise FetchError(_status_reason(self.status), f"status {self.status}", self.status)


def fetcher_for(case: Case, recipe: Recipe) -> Fetcher:
    if isinstance(case.page, int):
        return StatusFetcher(case.page)
    content_type = "application/json" if recipe.listing.format == "json" else "text/html"
    body = (FOLDER / case.page).read_text(encoding="utf-8")
    return RecordedFetcher({recipe.start_urls[0]: (content_type, body)})


def run_case(case: Case) -> RunDecision:
    recipe = load_recipe_file(FOLDER / case.recipe)
    budget = RunBudget(recipe.limits, clock=lambda: 0.0)
    fetcher = fetcher_for(case, recipe)
    fetcher.budget = budget
    return decide_outcome(
        stopped=False,
        has_recipe=True,
        listing=list_pass(recipe, fetcher, budget),
        previous_complete_seen=case.previous_complete_seen,
        details_left=0,
        has_empty_marker=recipe.listing.empty_marker is not None,
    )


@pytest.mark.parametrize("case", CASES, ids=lambda case: f"case_{case.number:02}")
def test_case(case: Case) -> None:
    decision = run_case(case)
    assert (decision.outcome, decision.reason, decision.complete) == (
        case.outcome,
        case.reason,
        case.complete,
    )


def test_only_the_truly_empty_pages_are_successful_empty() -> None:
    assert [case.number for case in CASES] == list(range(1, 21))
    empty = [case.number for case in CASES if run_case(case).outcome == Outcome.SUCCESSFUL_EMPTY]
    assert empty == [2, 19]
