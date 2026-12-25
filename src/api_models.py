"""Request and answer shapes of the HTTP service, and the error every route raises (SDD 10, 10.3)."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from src.delivery import Coverage
from src.models import (
    AttemptKind,
    AttemptState,
    Completeness,
    Criteria,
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

OwnerId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


class ApiError(Exception):
    """An answer other than success. The API turns it into the error body of SDD 10.3."""

    def __init__(self, status: int, code: str, message: str, details: list[str] | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = list(details or [])


class RegisterSiteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner_id: OwnerId
    url: str = Field(max_length=2000)
    name: str | None = Field(default=None, max_length=200)
    criteria: Criteria = Criteria()
    extra_hosts: list[str] = Field(default_factory=list, max_length=5)
    interval_seconds: int | None = Field(default=None, ge=3600, le=604800)


class RegisterSiteOut(BaseModel):
    site_id: int
    watch_id: int
    site_state: SiteState
    state_reason: str | None
    already_known: bool
    task_id: int | None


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


class RecipeSummary(BaseModel):
    version: int
    state: RecipeState
    origin: RecipeOrigin
    proven: bool
    created_at: datetime
    decided_at: datetime | None


class RecipeListOut(BaseModel):
    recipes: list[RecipeSummary]


class OwnerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner_id: OwnerId


class SiteSwitchOut(BaseModel):
    site_id: int
    stopped: bool


class StopAllOut(BaseModel):
    stop_all: bool


class OwnerRemovedOut(BaseModel):
    watches_deleted: int
    attempts_cleared: int
    recipes_cleared: int
    sites_retired: int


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


class VacancyOut(BaseModel):
    """One vacancy of a pull, with the keys of the example in SDD 10.2."""

    site_id: int
    vacancy_key: str
    key_strength: KeyStrength
    event: VacancyEvent
    status: VacancyStatus
    title: str
    url: str
    canonical_url: str
    company: str
    location: str | None
    description: str | None
    posting_id: str | None
    posted_at: str | None
    source_updated_at: str | None
    closes_at: str | None
    employment_type: str | None
    work_arrangement: str | None
    department: str | None
    pay: str | None
    language: str | None
    first_seen: datetime
    last_seen: datetime
    present_at_setup: bool
    changed_fields: list[str]
    recipe_version: int


class LastRunOut(BaseModel):
    run_id: int
    finished_at: datetime | None
    outcome: Outcome | None
    reason: Reason
    completeness: Completeness | None
    seen_count: int
    site_count: int | None


class PullOut(BaseModel):
    cursor: int
    has_more: bool
    vacancies: list[VacancyOut]
    coverage: Coverage
    last_run: LastRunOut | None


class HeldBackItem(BaseModel):
    title: str
    url: str
    location: str | None
    first_seen: datetime
    reason: Literal["role", "excluded_title", "location", "employment_type", "not_fetched"]


class HeldBackOut(BaseModel):
    total: int
    items: list[HeldBackItem]


class StartSetupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner_id: OwnerId
    max_cost_usd: Decimal = Field(gt=0, decimal_places=4)
    hint: str | None = Field(default=None, max_length=500)


class StartSetupOut(BaseModel):
    attempt_id: int
    task_id: int
    max_cost_usd: Decimal
    cap_usd: Decimal  # the service's cap per attempt, for display


class AttemptOut(BaseModel):
    attempt_id: int
    site_id: int
    kind: AttemptKind
    state: AttemptState
    max_cost_usd: Decimal
    spent_usd: Decimal
    calls: int
    fetches: int
    recipe_version: int | None
    report: dict[str, Any] | None
    started_at: datetime
    finished_at: datetime | None


class SetupOfferOut(BaseModel):
    site_id: int
    mode: AttemptKind  # "repair" when the site has a live recipe, else "setup"
    can_start: bool
    reason: str | None
    cap_usd: Decimal
    site_month_left_usd: Decimal
    total_month_left_usd: Decimal


class SiteCostOut(BaseModel):
    site_id: int
    name: str
    spent_usd: Decimal
    calls: int
    attempts: int


class CostOut(BaseModel):
    month: str
    service_spent_usd: Decimal
    service_cap_usd: Decimal
    site_cap_usd: Decimal
    attempt_cap_usd: Decimal
    sites: list[SiteCostOut]


class UpdateWatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner_id: OwnerId
    criteria: Criteria | None = None
    interval_seconds: int | None = Field(default=None, ge=3600, le=604800)
    clear_interval: bool = False
    status: WatchStatus | None = None


class WatchOut(BaseModel):
    watch_id: int
    site_id: int
    status: WatchStatus
    criteria: Criteria
    interval_seconds: int | None
    site_state: SiteState
    site_interval_seconds: int
    cursor_reset: bool


class LastRunSummary(BaseModel):
    run_id: int
    finished_at: datetime | None
    outcome: Outcome | None
    reason: Reason
    completeness: Completeness | None
    seen_count: int
    site_count: int | None
    new_count: int
    changed_count: int
    closed_count: int


class WatchSummary(BaseModel):
    watch_id: int
    status: WatchStatus
    criteria: Criteria
    interval_seconds: int | None
    last_match_at: datetime | None
    suggest_pause: bool


class SiteStatusOut(BaseModel):
    site_id: int
    name: str
    url: str
    state: SiteState
    state_reason: str | None
    stopped: bool
    interval_seconds: int
    next_run_at: datetime | None
    overdue: bool
    last_success_at: datetime | None
    consecutive_failures: int
    last_run: LastRunSummary | None
    active_recipe_version: int | None
    pending_recipe_version: int | None  # a proposed version that waits for a decision
    open_vacancies: int
    ai_spent_month_usd: Decimal
    watch: WatchSummary  # the caller's own watch only


class SitesOut(BaseModel):
    sites: list[SiteStatusOut]


class RunsOut(BaseModel):
    runs: list[RunOut]


class HealthOut(BaseModel):
    status: Literal["ok", "degraded", "down"]
    problems: list[str]  # plain sentences, empty when ok
    database: bool
    migrations: int  # rows in schema_migrations
    worker_enabled: bool  # SCRAPER_RUN_WORKER
    heartbeat_age_seconds: int | None  # None when no heartbeat was ever written
    queued_tasks: int
    running_tasks: int
    oldest_queued_seconds: int | None
    stop_all: bool
    sites_needing_attention: int
    sites_overdue: int
    version: str
