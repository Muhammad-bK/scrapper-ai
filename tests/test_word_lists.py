"""The fixed word lists match SDD 4.2 and the CHECK constraints of migration 0001."""

import re
from enum import StrEnum

import psycopg
import pytest

from src.models import (
    Completeness,
    DetailState,
    KeyStrength,
    Outcome,
    Reason,
    RecipeOrigin,
    RecipeState,
    RunKind,
    SiteState,
    TaskKind,
    TaskState,
    VacancyEvent,
    VacancyStatus,
    WatchStatus,
)

# Written out by hand from the table in SDD 4.2, so a change to an enum has to be made twice.
EXPECTED: list[tuple[type[StrEnum], list[str]]] = [
    (
        SiteState,
        [
            "registered",
            "setting_up",
            "awaiting_approval",
            "active",
            "needs_attention",
            "paused",
            "unsupported",
            "retired",
        ],
    ),
    (WatchStatus, ["active", "paused"]),
    (RecipeState, ["proposed", "active", "superseded", "rejected"]),
    (RecipeOrigin, ["hand", "plain", "ai"]),
    (RunKind, ["collect", "sample"]),
    (
        Outcome,
        [
            "results",
            "successful_empty",
            "skipped",
            "authentication_error",
            "partial_coverage",
            "total_failure",
        ],
    ),
    (
        Reason,
        [
            "none",
            "blocked",
            "robots_disallowed",
            "structure_changed",
            "timed_out",
            "rate_limited",
            "validation_failed",
            "unsupported",
            "limit_reached",
            "kill_switch",
            "site_error",
        ],
    ),
    (Completeness, ["verified", "unverified"]),
    (KeyStrength, ["strong", "medium", "weak"]),
    (DetailState, ["full", "listed_only", "incomplete"]),
    (VacancyStatus, ["open", "closed"]),
    (VacancyEvent, ["new", "changed", "closed", "reopened"]),
    (TaskKind, ["assess", "sample", "collect", "setup", "repair", "retention"]),
    (TaskState, ["queued", "running", "done", "failed"]),
]


@pytest.mark.parametrize(("enum", "words"), EXPECTED, ids=[enum.__name__ for enum, _ in EXPECTED])
def test_values_equal_the_sdd_list(enum: type[StrEnum], words: list[str]) -> None:
    assert {member.value for member in enum} == set(words)
    for member in enum:
        assert member.name == member.value.upper()


@pytest.mark.parametrize(
    ("table", "column", "enum"),
    [
        ("sites", "state", SiteState),
        ("runs", "outcome", Outcome),
        ("runs", "reason", Reason),
        ("tasks", "kind", TaskKind),
        ("vacancies", "detail_state", DetailState),
    ],
)
def test_database_check_allows_exactly_the_enum(
    db: str, table: str, column: str, enum: type[StrEnum]
) -> None:
    with psycopg.connect(db) as conn:
        rows = conn.execute(
            """
            SELECT pg_get_constraintdef(c.oid)
            FROM pg_constraint c
            JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey)
            WHERE c.contype = 'c' AND c.conrelid = %s::regclass AND a.attname = %s
            """,
            (table, column),
        ).fetchall()
    assert len(rows) == 1
    allowed = set(re.findall(r"'([a-z_]+)'", rows[0][0]))
    assert allowed == {member.value for member in enum}
