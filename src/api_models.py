"""Request and answer shapes of the HTTP service, and the error every route raises (SDD 10, 10.3)."""

from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, StringConstraints

from src.models import (
    Completeness,
    Outcome,
    Reason,
    RecipeOrigin,
    RecipeState,
    RunKind,
    SiteState,
    TaskKind,
    TaskState,
)

OwnerId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


class ApiError(Exception):
    """An answer other than success. The API turns it into the error body of SDD 10.3."""

    def __init__(self, status: int, code: str, message: str, details: list[str] | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = list(details or [])


class LoadRecipeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner_id: OwnerId
    recipe: dict[str, Any]


class RecipeOut(BaseModel):
    site_id: int
    version: int
    state: RecipeState
    origin: RecipeOrigin
    proven: bool
    recipe: dict[str, Any]
    sample: dict[str, Any] | None
    validation: dict[str, Any] | None
    created_at: datetime
    decided_at: datetime | None
    task_id: int | None = None


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner_id: OwnerId
    approve: bool


class DecisionOut(BaseModel):
    site_id: int
    version: int
    state: RecipeState
    site_state: SiteState
    task_id: int | None


class OwnerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner_id: OwnerId


class TaskOut(BaseModel):
    task_id: int
    kind: TaskKind
    state: TaskState
    site_id: int | None
    result: dict[str, Any] | None
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class RunOut(BaseModel):
    run_id: int
    site_id: int
    kind: RunKind
    started_at: datetime
    finished_at: datetime | None
    outcome: Outcome | None
    reason: Reason
    complete: bool
    completeness: Completeness | None
    seen_count: int
    site_count: int | None
    incomplete_count: int
    new_count: int
    changed_count: int
    closed_count: int
    pages: int
    requests: int
    bytes: int
    detail: str | None
