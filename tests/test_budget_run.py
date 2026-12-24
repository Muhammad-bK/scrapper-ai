from src.budget_run import RunBudget
from src.models import Limits

LIMITS = Limits(max_pages=3, max_requests=4, max_megabytes=1, max_seconds=10)


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_fresh_budget_is_not_exhausted() -> None:
    budget = RunBudget(LIMITS, clock=FakeClock())
    assert budget.exhausted() is None
    assert (budget.pages, budget.requests, budget.bytes) == (0, 0, 0)


def test_charge_counts_one_request_and_its_bytes() -> None:
    budget = RunBudget(LIMITS, clock=FakeClock())
    budget.charge(10)
    budget.charge(5)
    assert (budget.pages, budget.requests, budget.bytes) == (0, 2, 15)


def test_max_requests() -> None:
    budget = RunBudget(LIMITS, clock=FakeClock())
    for _ in range(LIMITS.max_requests - 1):
        budget.charge(0)
    assert budget.exhausted() is None
    budget.charge(0)
    assert budget.exhausted() == "max_requests"


def test_page_limit_is_not_part_of_exhausted() -> None:
    budget = RunBudget(LIMITS, clock=FakeClock())
    for _ in range(LIMITS.max_pages):
        assert budget.pages_left()
        budget.charge_page()
    assert budget.pages == LIMITS.max_pages
    assert not budget.pages_left()
    assert budget.exhausted() is None


def test_fresh_budget_has_pages_left() -> None:
    assert RunBudget(LIMITS, clock=FakeClock()).pages_left()


def test_max_megabytes() -> None:
    budget = RunBudget(LIMITS, clock=FakeClock())
    budget.charge(LIMITS.max_megabytes * 1_000_000 - 1)
    assert budget.exhausted() is None
    budget.charge(1)
    assert budget.exhausted() == "max_megabytes"


def test_max_seconds_is_named_first() -> None:
    clock = FakeClock()
    budget = RunBudget(LIMITS, clock=clock)
    for _ in range(LIMITS.max_requests):
        budget.charge(LIMITS.max_megabytes * 1_000_000)
    clock.now += LIMITS.max_seconds
    assert budget.exhausted() == "max_seconds"


def test_max_requests_is_named_before_max_megabytes() -> None:
    budget = RunBudget(LIMITS, clock=FakeClock())
    for _ in range(LIMITS.max_requests):
        budget.charge(LIMITS.max_megabytes * 1_000_000)
    assert budget.exhausted() == "max_requests"
