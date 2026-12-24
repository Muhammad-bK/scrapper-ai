"""The fixed word lists (SDD 4.2), the recipe format (SDD 5.2, 5.3) and shared criteria (SDD 9.1).

A recipe is data, never code. The models below accept nothing outside their shape.
"""

from enum import StrEnum
from typing import Literal, Self
from urllib.parse import urlsplit

import regex
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class SiteState(StrEnum):
    REGISTERED = "registered"
    SETTING_UP = "setting_up"
    AWAITING_APPROVAL = "awaiting_approval"
    ACTIVE = "active"
    NEEDS_ATTENTION = "needs_attention"
    PAUSED = "paused"
    UNSUPPORTED = "unsupported"
    RETIRED = "retired"


class WatchStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"


class RecipeState(StrEnum):
    PROPOSED = "proposed"
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    REJECTED = "rejected"


class RecipeOrigin(StrEnum):
    HAND = "hand"
    PLAIN = "plain"
    AI = "ai"


class RunKind(StrEnum):
    COLLECT = "collect"
    SAMPLE = "sample"


class Outcome(StrEnum):
    RESULTS = "results"
    SUCCESSFUL_EMPTY = "successful_empty"
    SKIPPED = "skipped"
    AUTHENTICATION_ERROR = "authentication_error"
    PARTIAL_COVERAGE = "partial_coverage"
    TOTAL_FAILURE = "total_failure"


class Reason(StrEnum):
    NONE = "none"
    BLOCKED = "blocked"
    ROBOTS_DISALLOWED = "robots_disallowed"
    STRUCTURE_CHANGED = "structure_changed"
    TIMED_OUT = "timed_out"
    RATE_LIMITED = "rate_limited"
    VALIDATION_FAILED = "validation_failed"
    UNSUPPORTED = "unsupported"
    LIMIT_REACHED = "limit_reached"
    KILL_SWITCH = "kill_switch"
    SITE_ERROR = "site_error"


class Completeness(StrEnum):
    VERIFIED = "verified"
    UNVERIFIED = "unverified"


class KeyStrength(StrEnum):
    STRONG = "strong"
    MEDIUM = "medium"
    WEAK = "weak"


class DetailState(StrEnum):
    FULL = "full"
    LISTED_ONLY = "listed_only"
    INCOMPLETE = "incomplete"


class VacancyStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class VacancyEvent(StrEnum):
    NEW = "new"
    CHANGED = "changed"
    CLOSED = "closed"
    REOPENED = "reopened"


class TaskKind(StrEnum):
    ASSESS = "assess"
    SAMPLE = "sample"
    COLLECT = "collect"
    SETUP = "setup"
    REPAIR = "repair"
    RETENTION = "retention"


class TaskState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class AttemptKind(StrEnum):
    SETUP = "setup"
    REPAIR = "repair"


class AttemptState(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    STOPPED_AT_CAP = "stopped_at_cap"


class AiCallStatus(StrEnum):
    RESERVED = "reserved"
    SETTLED = "settled"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


# --- Recipe format (SDD 5.2). Rule numbers R1 to R13 refer to SDD 5.3. ---

FieldName = Literal[
    "title", "url", "description", "company", "location", "posting_id",
    "posted_at", "updated_at", "closes_at", "employment_type",
    "work_arrangement", "department", "pay", "language",
]

DATE_FIELDS: frozenset[str] = frozenset({"posted_at", "updated_at", "closes_at"})


class Extractor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    css: str | None = Field(default=None, max_length=300)  # for HTML
    path: str | None = Field(default=None, max_length=200)  # for JSON
    main_text: bool = False  # whole-page text
    attr: str | None = Field(default=None, max_length=50)  # read an attribute
    regex: str | None = Field(default=None, max_length=200)  # keep part of the value
    template: str | None = Field(default=None, max_length=300)  # build a value around {value}
    date_format: str | None = Field(default=None, max_length=40)  # strptime format

    @model_validator(mode="after")
    def _check_extractor(self) -> Self:
        chosen = [self.css is not None, self.path is not None, self.main_text]
        if sum(chosen) != 1:
            raise ValueError("R1: an extractor sets exactly one of css, path, main_text")
        if self.attr is not None and self.css is None:
            raise ValueError("R2: attr is allowed only with css")
        if self.regex is not None:
            try:
                regex.compile(self.regex)
            except regex.error as exc:
                raise ValueError(f"R4: regex does not compile: {exc}") from exc
        if self.template is not None and self.template.count("{value}") != 1:
            raise ValueError("R5: template must contain {value} exactly once")
        return self


class FieldRule(Extractor):
    name: FieldName


class Marker(BaseModel):
    model_config = ConfigDict(extra="forbid")

    css: str | None = Field(default=None, max_length=300)
    path: str | None = Field(default=None, max_length=200)
    text: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _check_marker(self) -> Self:
        if sum(value is not None for value in (self.css, self.path, self.text)) != 1:
            raise ValueError("R7: a marker sets exactly one of css, path, text")
        return self


class Pagination(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["none", "next_link", "param"] = "none"
    next: Extractor | None = None
    param: str | None = Field(default=None, max_length=40)
    start: int = Field(default=1, ge=0, le=100000)
    step: int = Field(default=1, ge=1, le=1000)

    @model_validator(mode="after")
    def _check_pagination(self) -> Self:
        if self.kind == "next_link" and self.next is None:
            raise ValueError("R10: pagination kind next_link needs next")
        if self.kind == "param" and self.param is None:
            raise ValueError("R10: pagination kind param needs param")
        return self


def _check_unique_names(fields: list[FieldRule], where: str) -> None:
    names = [rule.name for rule in fields]
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        raise ValueError(f"R9: a field name appears at most once in {where}: {', '.join(repeated)}")


class Listing(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["html", "json"]
    item: Extractor
    fields: list[FieldRule] = Field(min_length=2, max_length=14)
    pagination: Pagination = Pagination()
    count: Extractor | None = None
    anchors: list[Marker] = Field(min_length=1, max_length=5)
    empty_marker: Marker | None = None

    @model_validator(mode="after")
    def _check_listing(self) -> Self:
        key = "css" if self.format == "html" else "path"
        parts: list[tuple[str, Extractor]] = [("item", self.item)]
        parts += [(f"field {rule.name}", rule) for rule in self.fields]
        if self.count is not None:
            parts.append(("count", self.count))
        if self.pagination.next is not None:
            parts.append(("pagination.next", self.pagination.next))
        for label, extractor in parts:
            if getattr(extractor, key) is None:
                raise ValueError(f"R8: in a listing with format {self.format}, {label} must use {key}")
        names = {rule.name for rule in self.fields}
        if not {"title", "url"} <= names:
            raise ValueError("R9: listing.fields must include title and url")
        _check_unique_names(self.fields, "listing.fields")
        return self


class Detail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["html", "json"] = "html"
    url_template: str | None = Field(default=None, max_length=300)
    fields: list[FieldRule] = Field(default_factory=list, max_length=14)
    structured_data: Literal["off", "fallback", "prefer"] = "fallback"
    anchors: list[Marker] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def _check_detail(self) -> Self:
        for rule in self.fields:
            if rule.main_text and rule.name != "description":
                raise ValueError(
                    f"R3: main_text is allowed only on the detail field named description, not {rule.name}"
                )
            if rule.date_format is not None and rule.name not in DATE_FIELDS:
                raise ValueError(
                    f"R6: date_format is allowed only on posted_at, updated_at and closes_at, not {rule.name}"
                )
        _check_unique_names(self.fields, "detail.fields")
        return self


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_pages: int = Field(default=50, ge=1, le=200)
    max_requests: int = Field(default=800, ge=1, le=2000)
    max_megabytes: int = Field(default=100, ge=1, le=500)
    max_seconds: int = Field(default=1800, ge=10, le=3600)


class Recipe(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    start_urls: list[str] = Field(min_length=1, max_length=5)
    listing: Listing
    detail: Detail | None = None
    limits: Limits = Limits()
    notes: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _check_recipe(self) -> Self:
        listing = self.listing
        for rule in listing.fields:
            if rule.date_format is not None and rule.name not in DATE_FIELDS:
                raise ValueError(
                    f"R6: date_format is allowed only on posted_at, updated_at and closes_at, not {rule.name}"
                )
        others = [
            ("item", listing.item),
            ("count", listing.count),
            ("pagination.next", listing.pagination.next),
        ]
        for label, extractor in others:
            if extractor is not None and extractor.date_format is not None:
                raise ValueError(
                    f"R6: date_format is allowed only on posted_at, updated_at and closes_at, not {label}"
                )
        names = {rule.name for rule in listing.fields}
        if self.detail is None and "description" not in names:
            raise ValueError("R11: without detail, listing.fields must include description")
        if self.detail is not None and self.detail.url_template is not None:
            template = self.detail.url_template
            rest = template.replace("{posting_id}", "")
            if rest == template or "{" in rest or "}" in rest:
                raise ValueError(
                    "R12: detail.url_template must contain {posting_id} and no other placeholder"
                )
            if "posting_id" not in names:
                raise ValueError("R12: detail.url_template needs posting_id in listing.fields")
        for url in self.start_urls:
            if not url.startswith(("http://", "https://")) or not urlsplit(url).hostname:
                raise ValueError(
                    "R13: every start_urls entry starts with http:// or https:// and names a host"
                )
        return self


def recipe_hosts(recipe: Recipe) -> set[str]:
    """The lower-case host of every start URL, plus the host of detail.url_template when it is set."""
    urls = list(recipe.start_urls)
    if recipe.detail is not None and recipe.detail.url_template is not None:
        urls.append(recipe.detail.url_template)
    hosts: set[str] = set()
    for url in urls:
        host = urlsplit(url).hostname
        if host:
            hosts.add(host.lower())
    return hosts


# --- Shared criteria (SDD 9.1). The only thing the scraper keeps about a user besides an opaque id. ---

CRITERIA_MAX_ENTRIES = 50
CRITERIA_MAX_ENTRY_LENGTH = 80


class Criteria(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_keywords: list[str] = []
    excluded_title_keywords: list[str] = []
    locations: list[str] = []
    remote: bool | None = None
    employment_types: list[str] = []
    seniority: list[str] = []
    languages: list[str] = []

    @field_validator(
        "role_keywords", "excluded_title_keywords", "locations", "employment_types", "seniority", "languages"
    )
    @classmethod
    def _clean_list(cls, entries: list[str]) -> list[str]:
        """Strip entries, drop empty ones and repeats (ignoring case), then enforce the size limits."""
        cleaned: list[str] = []
        seen: set[str] = set()
        for entry in entries:
            text = entry.strip()
            if not text or text.casefold() in seen:
                continue
            seen.add(text.casefold())
            cleaned.append(text)
        if len(cleaned) > CRITERIA_MAX_ENTRIES:
            raise ValueError(f"a criteria list holds at most {CRITERIA_MAX_ENTRIES} entries")
        if any(len(text) > CRITERIA_MAX_ENTRY_LENGTH for text in cleaned):
            raise ValueError(f"a criteria entry is at most {CRITERIA_MAX_ENTRY_LENGTH} characters")
        return cleaned
