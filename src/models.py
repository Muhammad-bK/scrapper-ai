"""The fixed word lists, spelled as the database and the interface spell them (SDD 4.2)."""

from enum import StrEnum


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
