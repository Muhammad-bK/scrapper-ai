"""The AI budget (SDD 12.7). Every paid call is bounded before it starts (SEC-12).

A call is reserved at its worst-case cost before it is sent, under one advisory lock, so two threads can
never both fit into the same room under a cap. A model with no price is refused: an unknown price means
no reliable bound. Money is Decimal only.
"""

import re
from datetime import UTC, datetime
from decimal import ROUND_CEILING, Decimal
from typing import Literal

from src.config import get_settings
from src.db import connection
from src.models import AiCallStatus, AttemptKind

BUDGET_LOCK_KEY = 724200
HINT_MAX_CHARS = 500
CHARS_PER_TOKEN = 3
_MILLION = Decimal(1_000_000)
_FOUR_DECIMALS = Decimal("0.0001")
_MONTH = re.compile(r"[1-9][0-9]{3}-(0[1-9]|1[0-2])")

RefusalCap = Literal["no_price", "attempt", "site_month", "total_month"]

# What one ai_calls row counts as (SDD 12.7): reserved and uncertain at the reserved amount, settled at
# the real cost, failed as zero.
_COUNTED = """
    CASE status
        WHEN 'reserved' THEN reserved_usd
        WHEN 'uncertain' THEN reserved_usd
        WHEN 'settled' THEN cost_usd
        ELSE 0
    END
"""
_MONTH_START = "(date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')"


class BudgetRefused(Exception):
    """An AI call that would not fit under a cap, or whose model has no price."""

    def __init__(self, cap: RefusalCap) -> None:
        super().__init__(cap)
        self.cap: RefusalCap = cap


def _round_up(amount: Decimal) -> Decimal:
    return amount.quantize(_FOUR_DECIMALS, rounding=ROUND_CEILING)


def price_for(model: str) -> tuple[Decimal, Decimal] | None:
    """Input and output price per million tokens, or None when the model or its price is unknown."""
    settings = get_settings()
    if model == settings.llm_model:
        prices = (settings.llm_price_input_usd_per_mtok, settings.llm_price_output_usd_per_mtok)
    elif settings.llm_model_strong and model == settings.llm_model_strong:
        prices = (settings.llm_strong_price_input_usd_per_mtok, settings.llm_strong_price_output_usd_per_mtok)
    else:
        return None
    price_in, price_out = prices
    if price_in is None or price_out is None:
        return None
    return price_in, price_out


def _cost(prices: tuple[Decimal, Decimal], input_tokens: int, output_tokens: int) -> Decimal:
    price_in, price_out = prices
    return _round_up(
        Decimal(input_tokens) * price_in / _MILLION + Decimal(output_tokens) * price_out / _MILLION
    )


def _input_tokens(prompt_chars: int) -> int:
    return -(-prompt_chars // CHARS_PER_TOKEN)


def estimate_usd(model: str, prompt_chars: int, max_output_tokens: int) -> Decimal:
    """The worst-case cost of one call, rounded up to four decimals. A model with no price raises."""
    if prompt_chars < 0 or max_output_tokens < 0:
        raise ValueError("prompt_chars and max_output_tokens must not be negative")
    prices = price_for(model)
    if prices is None:
        raise BudgetRefused("no_price")
    return _cost(prices, _input_tokens(prompt_chars), max_output_tokens)


def create_attempt(site_id: int, kind: AttemptKind, max_cost_usd: Decimal,
                   requested_by: str, hint: str | None) -> int:
    """Store a new running AI attempt and return its id."""
    if not isinstance(max_cost_usd, Decimal):
        raise ValueError("max_cost_usd must be a Decimal")
    if not max_cost_usd.is_finite() or max_cost_usd <= 0 or max_cost_usd > get_settings().ai_cap_attempt_usd:
        raise ValueError("max_cost_usd must be above zero and at most the attempt cap")
    if hint is not None:
        hint = hint[:HINT_MAX_CHARS]
    with connection() as conn:
        row = conn.execute(
            "INSERT INTO ai_attempts (site_id, kind, max_cost_usd, requested_by, hint)"
            " VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (site_id, AttemptKind(kind), max_cost_usd, requested_by, hint),
        ).fetchone()
    return row["id"]


def reserve(attempt_id: int, model: str, prompt_chars: int, max_output_tokens: int,
            purpose: str = "setup") -> int:
    """Reserve the worst-case cost of one call and return its ai_calls id, or raise BudgetRefused."""
    settings = get_settings()
    with connection() as conn, conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (BUDGET_LOCK_KEY,))
        if price_for(model) is None:
            raise BudgetRefused("no_price")
        estimate = estimate_usd(model, prompt_chars, max_output_tokens)
        attempt = conn.execute(
            "SELECT site_id, max_cost_usd FROM ai_attempts WHERE id = %s FOR UPDATE", (attempt_id,)
        ).fetchone()
        if attempt is None:
            raise ValueError("attempt not found")
        sums = conn.execute(
            f"""
            SELECT
                COALESCE(SUM({_COUNTED}) FILTER (WHERE attempt_id = %(attempt)s), 0) AS attempt_sum,
                COALESCE(SUM({_COUNTED}) FILTER (WHERE site_id = %(site)s
                                                 AND created_at >= {_MONTH_START}), 0) AS site_sum,
                COALESCE(SUM({_COUNTED}) FILTER (WHERE created_at >= {_MONTH_START}), 0) AS total_sum
            FROM ai_calls
            WHERE attempt_id = %(attempt)s OR created_at >= {_MONTH_START}
            """,
            {"attempt": attempt_id, "site": attempt["site_id"]},
        ).fetchone()
        if sums["attempt_sum"] + estimate > attempt["max_cost_usd"]:
            raise BudgetRefused("attempt")
        if sums["site_sum"] + estimate > settings.ai_cap_site_month_usd:
            raise BudgetRefused("site_month")
        if sums["total_sum"] + estimate > settings.ai_cap_total_month_usd:
            raise BudgetRefused("total_month")
        row = conn.execute(
            "INSERT INTO ai_calls (attempt_id, site_id, purpose, provider, model, reserved_usd, status)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (attempt_id, attempt["site_id"], purpose, settings.llm_provider, model, estimate,
             AiCallStatus.RESERVED),
        ).fetchone()
        conn.execute("UPDATE ai_attempts SET calls = calls + 1 WHERE id = %s", (attempt_id,))
    return row["id"]


def settle(call_id: int, input_tokens: int | None, output_tokens: int | None) -> None:
    """Record the real cost of a finished call. Unknown token counts cost the reserved amount."""
    with connection() as conn, conn.transaction():
        call = conn.execute(
            "SELECT model, reserved_usd FROM ai_calls WHERE id = %s FOR UPDATE", (call_id,)
        ).fetchone()
        if call is None:
            raise ValueError("call not found")
        prices = price_for(call["model"])
        if input_tokens is None or output_tokens is None or prices is None:
            cost = call["reserved_usd"]
        else:
            if input_tokens < 0 or output_tokens < 0:
                raise ValueError("token counts must not be negative")
            cost = _cost(prices, input_tokens, output_tokens)
        conn.execute(
            "UPDATE ai_calls SET status = %s, input_tokens = %s, output_tokens = %s, cost_usd = %s"
            " WHERE id = %s",
            (AiCallStatus.SETTLED, input_tokens, output_tokens, cost, call_id),
        )


def mark_failed(call_id: int, charged: bool | None) -> None:
    """A failed call. Only one known not to be charged stops counting; else it counts at its reservation."""
    status = AiCallStatus.FAILED if charged is False else AiCallStatus.UNCERTAIN
    with connection() as conn:
        cursor = conn.execute("UPDATE ai_calls SET status = %s WHERE id = %s", (status, call_id))
        if cursor.rowcount == 0:
            raise ValueError("call not found")


def attempt_spent(attempt_id: int) -> Decimal:
    """What one attempt's calls count for, by the rule in SDD 12.7."""
    with connection() as conn:
        row = conn.execute(
            f"SELECT COALESCE(SUM({_COUNTED}), 0) AS spent FROM ai_calls WHERE attempt_id = %s",
            (attempt_id,),
        ).fetchone()
    return Decimal(row["spent"])


def month_totals(site_id: int | None = None) -> dict:
    """This month's (UTC) counted spend and number of calls, for one site or for all sites."""
    with connection() as conn:
        row = conn.execute(
            f"""
            SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM') AS month,
                   COALESCE(SUM({_COUNTED}), 0) AS spent_usd,
                   COUNT(*) AS calls
            FROM ai_calls
            WHERE created_at >= {_MONTH_START}
              AND (%(site)s::bigint IS NULL OR site_id = %(site)s::bigint)
            """,
            {"site": site_id},
        ).fetchone()
    return {"month": row["month"], "spent_usd": Decimal(row["spent_usd"]), "calls": int(row["calls"])}


def cost_overview(owner_id: str, month: str | None = None) -> dict:
    """What AI set-up and repair cost in one UTC month: per site the owner watches, and for the service.

    Money has four decimals. An attempt counts in the month it started. A month that is not `YYYY-MM`
    raises ValueError.
    """
    if month is None:
        month = datetime.now(UTC).strftime("%Y-%m")
    if not _MONTH.fullmatch(month):
        raise ValueError("month must be written as YYYY-MM")
    in_month = (
        "{column} >= (%(start)s::timestamp AT TIME ZONE 'UTC')"
        " AND {column} < ((%(start)s::timestamp + interval '1 month') AT TIME ZONE 'UTC')"
    )
    calls_in_month = in_month.format(column="created_at")
    values = {"owner": owner_id, "start": f"{month}-01"}
    with connection() as conn, conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")  # sums that agree
        total = conn.execute(
            f"SELECT COALESCE(SUM({_COUNTED}), 0) AS spent FROM ai_calls WHERE {calls_in_month}", values
        ).fetchone()
        sites = conn.execute(
            f"""
            SELECT s.id AS site_id, s.name, c.spent_usd, c.calls, a.attempts
            FROM sites s
            JOIN watches w ON w.site_id = s.id AND w.owner_id = %(owner)s
            CROSS JOIN LATERAL (
                SELECT COALESCE(SUM({_COUNTED}), 0) AS spent_usd, COUNT(*) AS calls
                FROM ai_calls WHERE site_id = s.id AND {calls_in_month}
            ) c
            CROSS JOIN LATERAL (
                SELECT COUNT(*) AS attempts
                FROM ai_attempts WHERE site_id = s.id AND {in_month.format(column="started_at")}
            ) a
            ORDER BY s.name, s.id
            """,
            values,
        ).fetchall()
    settings = get_settings()
    return {
        "month": month,
        "service_spent_usd": _four(total["spent"]),
        "service_cap_usd": _four(settings.ai_cap_total_month_usd),
        "site_cap_usd": _four(settings.ai_cap_site_month_usd),
        "attempt_cap_usd": _four(settings.ai_cap_attempt_usd),
        "sites": [{**row, "spent_usd": _four(row["spent_usd"])} for row in sites],
    }


def _four(amount: Decimal) -> Decimal:
    return Decimal(amount).quantize(_FOUR_DECIMALS)
