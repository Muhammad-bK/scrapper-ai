-- Migration 0001: every core table of the Job Scraper except the two AI tables (SDD 4.4).
-- Copied exactly from SDD section 4.4: sites, watches, recipes, runs, vacancies, tasks and the rest.
-- An applied migration is never edited. A schema change is a new numbered file.

CREATE TABLE sites (
    id                    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    url                   TEXT NOT NULL UNIQUE,
    name                  TEXT NOT NULL,
    state                 TEXT NOT NULL DEFAULT 'registered'
        CHECK (state IN ('registered','setting_up','awaiting_approval','active',
                         'needs_attention','paused','unsupported','retired')),
    state_reason          TEXT,
    allowed_hosts         TEXT[] NOT NULL,
    interval_seconds      INTEGER NOT NULL DEFAULT 21600
        CHECK (interval_seconds BETWEEN 3600 AND 604800),
    next_run_at           TIMESTAMPTZ,
    consecutive_failures  INTEGER NOT NULL DEFAULT 0,
    stopped               BOOLEAN NOT NULL DEFAULT false,
    assessment            JSONB,
    last_run_id           BIGINT,
    last_success_at       TIMESTAMPTZ,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE watches (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    site_id           BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    owner_id          TEXT NOT NULL CHECK (owner_id ~ '^[A-Za-z0-9_-]{1,64}$'),
    criteria          JSONB NOT NULL DEFAULT '{}'::jsonb,
    status            TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','paused')),
    interval_seconds  INTEGER CHECK (interval_seconds BETWEEN 3600 AND 604800),
    last_match_at     TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (site_id, owner_id)
);
CREATE INDEX watches_owner ON watches (owner_id);

CREATE TABLE recipes (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    site_id     BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    version     INTEGER NOT NULL,
    state       TEXT NOT NULL DEFAULT 'proposed'
        CHECK (state IN ('proposed','active','superseded','rejected')),
    origin      TEXT NOT NULL CHECK (origin IN ('hand','plain','ai')),
    body        JSONB NOT NULL,
    proven      BOOLEAN NOT NULL DEFAULT false,
    sample      JSONB,
    validation  JSONB,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at  TIMESTAMPTZ,
    decided_by  TEXT,
    UNIQUE (site_id, version)
);
CREATE UNIQUE INDEX recipes_one_active ON recipes (site_id) WHERE state = 'active';

CREATE TABLE runs (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    site_id           BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    recipe_id         BIGINT REFERENCES recipes(id) ON DELETE SET NULL,
    kind              TEXT NOT NULL CHECK (kind IN ('collect','sample')),
    started_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at       TIMESTAMPTZ,
    outcome           TEXT CHECK (outcome IN ('results','successful_empty','skipped',
                          'authentication_error','partial_coverage','total_failure')),
    reason            TEXT NOT NULL DEFAULT 'none'
        CHECK (reason IN ('none','blocked','robots_disallowed','structure_changed','timed_out',
                          'rate_limited','validation_failed','unsupported','limit_reached',
                          'kill_switch','site_error')),
    complete          BOOLEAN NOT NULL DEFAULT false,
    completeness      TEXT CHECK (completeness IN ('verified','unverified')),
    seen_count        INTEGER NOT NULL DEFAULT 0,
    site_count        INTEGER,
    incomplete_count  INTEGER NOT NULL DEFAULT 0,
    new_count         INTEGER NOT NULL DEFAULT 0,
    changed_count     INTEGER NOT NULL DEFAULT 0,
    closed_count      INTEGER NOT NULL DEFAULT 0,
    pages             INTEGER NOT NULL DEFAULT 0,
    requests          INTEGER NOT NULL DEFAULT 0,
    bytes             BIGINT NOT NULL DEFAULT 0,
    detail            TEXT
);
CREATE INDEX runs_site_started ON runs (site_id, started_at DESC);

CREATE SEQUENCE vacancy_change_seq;

CREATE TABLE vacancies (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    site_id            BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    vacancy_key        TEXT NOT NULL,
    key_strength       TEXT NOT NULL CHECK (key_strength IN ('strong','medium','weak')),
    posting_id         TEXT,
    url                TEXT NOT NULL,
    canonical_url      TEXT NOT NULL,
    title              TEXT NOT NULL,
    company            TEXT NOT NULL,
    location           TEXT,
    description        TEXT,
    posted_at          TEXT,
    source_updated_at  TEXT,
    closes_at          TEXT,
    employment_type    TEXT,
    work_arrangement   TEXT,
    department         TEXT,
    pay                TEXT,
    language           TEXT,
    detail_state       TEXT NOT NULL CHECK (detail_state IN ('full','listed_only','incomplete')),
    status             TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed')),
    first_seen         TIMESTAMPTZ NOT NULL,
    last_seen          TIMESTAMPTZ NOT NULL,
    closed_at          TIMESTAMPTZ,
    present_at_setup   BOOLEAN NOT NULL DEFAULT false,
    last_event         TEXT NOT NULL DEFAULT 'new'
        CHECK (last_event IN ('new','changed','closed','reopened')),
    changed_fields     TEXT[] NOT NULL DEFAULT '{}',
    missed_runs        INTEGER NOT NULL DEFAULT 0,
    list_fingerprint   TEXT NOT NULL,
    detail_fetched_at  TIMESTAMPTZ,
    recipe_version     INTEGER NOT NULL,
    change_seq         BIGINT NOT NULL,
    text_removed_at    TIMESTAMPTZ,
    UNIQUE (site_id, vacancy_key)
);
CREATE INDEX vacancies_site_seq ON vacancies (site_id, change_seq);
CREATE INDEX vacancies_site_status ON vacancies (site_id, status);

CREATE TABLE tasks (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind         TEXT NOT NULL
        CHECK (kind IN ('assess','sample','collect','setup','repair','retention')),
    site_id      BIGINT REFERENCES sites(id) ON DELETE CASCADE,
    payload      JSONB NOT NULL DEFAULT '{}'::jsonb,
    state        TEXT NOT NULL DEFAULT 'queued'
        CHECK (state IN ('queued','running','done','failed')),
    run_after    TIMESTAMPTZ NOT NULL DEFAULT now(),
    lease_until  TIMESTAMPTZ,
    attempts     INTEGER NOT NULL DEFAULT 0,
    result       JSONB,
    error        TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at  TIMESTAMPTZ
);
CREATE UNIQUE INDEX tasks_one_open_per_site_kind
    ON tasks (site_id, kind) WHERE state IN ('queued','running');
CREATE INDEX tasks_due ON tasks (state, run_after);

CREATE TABLE recorded_pages (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    recipe_id     BIGINT NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    url_hash      TEXT NOT NULL,
    url_shown     TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('list','detail')),
    content_type  TEXT NOT NULL,
    body          TEXT NOT NULL,
    fetched_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (recipe_id, url_hash)
);

CREATE TABLE fetch_counters (
    site_id   BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    day       DATE NOT NULL,
    requests  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (site_id, day)
);

CREATE TABLE robots_cache (
    host        TEXT PRIMARY KEY,
    fetched_at  TIMESTAMPTZ NOT NULL,
    status      INTEGER NOT NULL,
    body        TEXT NOT NULL DEFAULT ''
);

CREATE TABLE service_state (
    key    TEXT PRIMARY KEY,
    value  JSONB NOT NULL
);
INSERT INTO service_state (key, value) VALUES ('stop_all', 'false'::jsonb);
