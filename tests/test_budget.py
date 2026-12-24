"""The AI budget (SDD 12.7): no call starts unless its worst case fits under all three caps."""

import re
import threading
from collections.abc import Iterator
from decimal import Decimal

import pytest

from src.budget import (
    BudgetRefused,
    attempt_spent,
    create_attempt,
    estimate_usd,
    mark_failed,
    month_totals,
    price_for,
    reserve,
    settle,
)
from src.config import get_settings, reset_settings_cache
from src.db import connection
from src.models import AttemptKind
from src.sites import create_site

MODEL = "test-model"
STRONG = "test-model-strong"
FIT = Decimal("0.0100")  # room for one call of 0.0090, not two


@pytest.fixture
def priced(db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Input 1.00 and output 2.00 per million tokens for LLM_MODEL. No strong model."""
    monkeypatch.setenv("LLM_MODEL", MODEL)
    monkeypatch.setenv("LLM_PRICE_INPUT_USD_PER_MTOK", "1.00")
    monkeypatch.setenv("LLM_PRICE_OUTPUT_USD_PER_MTOK", "2.00")
    for name in ("LLM_MODEL_STRONG", "LLM_STRONG_PRICE_INPUT_USD_PER_MTOK",
                 "LLM_STRONG_PRICE_OUTPUT_USD_PER_MTOK"):
        monkeypatch.delenv(name, raising=False)
    reset_settings_cache()
    yield db
    reset_settings_cache()


def _set(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)
    reset_settings_cache()


def _site(letter: str = "a") -> int:
    return create_site(f"https://{letter}.example.test/careers/", f"Site {letter}", [])


def _attempt(site_id: int, max_cost: Decimal = FIT) -> int:
    return create_attempt(site_id, AttemptKind.SETUP, max_cost, "owner-1", None)


def _call(call_id: int) -> dict:
    with connection() as conn:
        return conn.execute("SELECT * FROM ai_calls WHERE id = %s", (call_id,)).fetchone()


def _calls_count() -> int:
    with connection() as conn:
        return conn.execute("SELECT count(*) AS n FROM ai_calls").fetchone()["n"]


def _reserve(attempt_id: int, model: str = MODEL) -> int:
    # 3000 characters and 4000 output tokens cost 0.0090 at the test prices.
    return reserve(attempt_id, model, 3000, 4000)


# --- Prices and estimates ---


def test_estimate(priced: str) -> None:
    assert estimate_usd(MODEL, 3000, 4000) == Decimal("0.0090")


def test_estimate_is_rounded_up(priced: str) -> None:
    assert estimate_usd(MODEL, 1, 1) == Decimal("0.0001")


def test_estimate_uses_decimal(priced: str) -> None:
    assert isinstance(estimate_usd(MODEL, 3001, 0), Decimal)
    # 3001 characters are 1001 input tokens.
    assert estimate_usd(MODEL, 3001, 0) == Decimal("0.0011")


def test_price_for_models(priced: str, monkeypatch: pytest.MonkeyPatch) -> None:
    assert price_for(MODEL) == (Decimal("1.00"), Decimal("2.00"))
    assert price_for("unknown-model") is None
    assert price_for(STRONG) is None
    _set(monkeypatch, "LLM_MODEL_STRONG", STRONG)
    assert price_for(STRONG) is None  # named, but has no price
    _set(monkeypatch, "LLM_STRONG_PRICE_INPUT_USD_PER_MTOK", "3.00")
    assert price_for(STRONG) is None  # only half a price
    _set(monkeypatch, "LLM_STRONG_PRICE_OUTPUT_USD_PER_MTOK", "15.00")
    assert price_for(STRONG) == (Decimal("3.00"), Decimal("15.00"))


def test_unset_price_gives_none(priced: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_PRICE_OUTPUT_USD_PER_MTOK")
    reset_settings_cache()
    assert price_for(MODEL) is None


# --- Attempts ---


def test_attempt_above_cap_raises(priced: str) -> None:
    site_id = _site()
    with pytest.raises(ValueError):
        _attempt(site_id, get_settings().ai_cap_attempt_usd + Decimal("0.0001"))


@pytest.mark.parametrize("amount", ["0", "-0.01", "NaN"])
def test_attempt_zero_or_negative_raises(priced: str, amount: str) -> None:
    site_id = _site()
    with pytest.raises(ValueError):
        _attempt(site_id, Decimal(amount))


def test_attempt_hint_is_cut(priced: str) -> None:
    attempt_id = create_attempt(_site(), AttemptKind.REPAIR, FIT, "owner-1", "h" * 600)
    with connection() as conn:
        row = conn.execute("SELECT * FROM ai_attempts WHERE id = %s", (attempt_id,)).fetchone()
    assert row["hint"] == "h" * 500
    assert row["kind"] == "repair"
    assert row["state"] == "running"
    assert row["max_cost_usd"] == FIT


# --- Reservations ---


def test_no_price_is_refused_and_writes_nothing(priced: str) -> None:
    attempt_id = _attempt(_site())
    with pytest.raises(BudgetRefused) as refused:
        _reserve(attempt_id, "unknown-model")
    assert refused.value.cap == "no_price"
    assert _calls_count() == 0


def test_reservation_that_fits(priced: str) -> None:
    attempt_id = _attempt(_site())
    call_id = _reserve(attempt_id)
    assert isinstance(call_id, int)
    call = _call(call_id)
    assert call["status"] == "reserved"
    assert call["reserved_usd"] == Decimal("0.0090")
    assert call["cost_usd"] is None
    assert call["model"] == MODEL
    assert call["provider"] == get_settings().llm_provider
    assert call["purpose"] == "setup"
    with connection() as conn:
        calls = conn.execute("SELECT calls FROM ai_attempts WHERE id = %s", (attempt_id,)).fetchone()["calls"]
    assert calls == 1


def test_purpose_is_stored(priced: str) -> None:
    call_id = reserve(_attempt(_site()), MODEL, 3000, 4000, purpose="repair")
    assert _call(call_id)["purpose"] == "repair"


def test_attempt_cap(priced: str) -> None:
    attempt_id = _attempt(_site())
    _reserve(attempt_id)
    with pytest.raises(BudgetRefused) as refused:
        _reserve(attempt_id)
    assert refused.value.cap == "attempt"
    assert _calls_count() == 1


def test_exactly_at_cap_fits(priced: str) -> None:
    attempt_id = _attempt(_site(), Decimal("0.0090"))
    _reserve(attempt_id)
    assert attempt_spent(attempt_id) == Decimal("0.0090")


def test_settle_frees_room(priced: str) -> None:
    attempt_id = _attempt(_site())
    call_id = _reserve(attempt_id)
    settle(call_id, 100, 200)  # 0.0001 + 0.0004 = 0.0005
    call = _call(call_id)
    assert call["status"] == "settled"
    assert call["cost_usd"] == Decimal("0.0005")
    assert call["input_tokens"] == 100
    assert call["output_tokens"] == 200
    assert attempt_spent(attempt_id) == Decimal("0.0005")
    _reserve(attempt_id)
    assert attempt_spent(attempt_id) == Decimal("0.0095")


def test_settle_rounds_up(priced: str) -> None:
    call_id = _reserve(_attempt(_site()))
    settle(call_id, 1, 0)
    assert _call(call_id)["cost_usd"] == Decimal("0.0001")


def test_settle_with_unknown_tokens_costs_the_reservation(priced: str) -> None:
    call_id = _reserve(_attempt(_site()))
    settle(call_id, None, 50)
    call = _call(call_id)
    assert call["status"] == "settled"
    assert call["cost_usd"] == Decimal("0.0090")


def test_failed_not_charged_frees_room(priced: str) -> None:
    attempt_id = _attempt(_site())
    call_id = _reserve(attempt_id)
    mark_failed(call_id, False)
    assert _call(call_id)["status"] == "failed"
    assert attempt_spent(attempt_id) == Decimal("0")
    _reserve(attempt_id)


@pytest.mark.parametrize("charged", [None, True])
def test_failed_maybe_charged_keeps_counting(priced: str, charged: bool | None) -> None:
    attempt_id = _attempt(_site())
    call_id = _reserve(attempt_id)
    mark_failed(call_id, charged)
    assert _call(call_id)["status"] == "uncertain"
    assert attempt_spent(attempt_id) == Decimal("0.0090")
    with pytest.raises(BudgetRefused) as refused:
        _reserve(attempt_id)
    assert refused.value.cap == "attempt"


def test_missing_rows_raise(priced: str) -> None:
    with pytest.raises(ValueError):
        _reserve(999_999)
    with pytest.raises(ValueError):
        settle(999_999, 1, 1)
    with pytest.raises(ValueError):
        mark_failed(999_999, False)


# --- Monthly caps ---


def test_site_cap(priced: str, monkeypatch: pytest.MonkeyPatch) -> None:
    _set(monkeypatch, "AI_CAP_SITE_MONTH_USD", "0.0100")
    site_a = _site("a")
    _reserve(_attempt(site_a))
    with pytest.raises(BudgetRefused) as refused:
        _reserve(_attempt(site_a))
    assert refused.value.cap == "site_month"
    _reserve(_attempt(_site("b")))


def test_total_cap(priced: str, monkeypatch: pytest.MonkeyPatch) -> None:
    _set(monkeypatch, "AI_CAP_TOTAL_MONTH_USD", "0.0100")
    _reserve(_attempt(_site("a")))
    with pytest.raises(BudgetRefused) as refused:
        _reserve(_attempt(_site("b")))
    assert refused.value.cap == "total_month"
    assert _calls_count() == 1


def test_last_month_does_not_count(priced: str, monkeypatch: pytest.MonkeyPatch) -> None:
    _set(monkeypatch, "AI_CAP_SITE_MONTH_USD", "0.0100")
    site_id = _site()
    old_call = _reserve(_attempt(site_id))
    with connection() as conn:
        conn.execute(
            "UPDATE ai_calls SET created_at ="
            " date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC' - interval '1 second'"
            " WHERE id = %s",
            (old_call,),
        )
    _reserve(_attempt(site_id))
    assert month_totals(site_id)["calls"] == 1
    assert month_totals(site_id)["spent_usd"] == Decimal("0.0090")


def test_month_totals(priced: str) -> None:
    site_a, site_b = _site("a"), _site("b")
    settled = _reserve(_attempt(site_a))
    settle(settled, 100, 200)  # 0.0005
    uncertain = _reserve(_attempt(site_a))
    mark_failed(uncertain, None)  # 0.0090
    failed = _reserve(_attempt(site_b))
    mark_failed(failed, False)  # 0
    other = _reserve(_attempt(site_b))
    settle(other, 1000, 0)  # 0.0010

    everything = month_totals()
    assert re.fullmatch(r"\d{4}-\d{2}", everything["month"])
    with connection() as conn:
        expected_month = conn.execute(
            "SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM') AS m"
        ).fetchone()["m"]
    assert everything["month"] == expected_month
    assert everything["spent_usd"] == Decimal("0.0105")
    assert everything["calls"] == 4
    assert month_totals(site_a) == {"month": expected_month, "spent_usd": Decimal("0.0095"), "calls": 2}
    assert month_totals(site_b)["spent_usd"] == Decimal("0.0010")


def test_month_totals_empty(priced: str) -> None:
    totals = month_totals(_site())
    assert totals["spent_usd"] == Decimal("0")
    assert totals["calls"] == 0


# --- Races ---


def _race(attempt_ids: list[int]) -> tuple[list[int], list[BaseException]]:
    barrier = threading.Barrier(len(attempt_ids))
    won: list[int] = []
    lost: list[BaseException] = []
    lock = threading.Lock()

    def run(attempt_id: int) -> None:
        barrier.wait()
        try:
            call_id = _reserve(attempt_id)
        except BaseException as exc:  # collected and checked by the test
            with lock:
                lost.append(exc)
        else:
            with lock:
                won.append(call_id)

    threads = [threading.Thread(target=run, args=(attempt_id,)) for attempt_id in attempt_ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return won, lost


@pytest.mark.parametrize("round_", range(5))
def test_two_threads_with_room_for_one(priced: str, round_: int) -> None:
    attempt_id = _attempt(_site())
    won, lost = _race([attempt_id, attempt_id])
    assert len(won) == 1
    assert len(lost) == 1
    assert isinstance(lost[0], BudgetRefused) and lost[0].cap == "attempt"
    assert attempt_spent(attempt_id) == Decimal("0.0090")


def test_many_threads_never_pass_the_total_cap(priced: str, monkeypatch: pytest.MonkeyPatch) -> None:
    _set(monkeypatch, "AI_CAP_TOTAL_MONTH_USD", "0.0300")  # room for three calls
    attempts = [_attempt(_site(letter)) for letter in "abcdefgh"]
    won, lost = _race(attempts)
    assert len(won) == 3
    assert all(isinstance(exc, BudgetRefused) and exc.cap == "total_month" for exc in lost)
    assert month_totals()["spent_usd"] == Decimal("0.0270")
