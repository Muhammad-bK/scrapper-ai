-- Migration 0002: the two AI tables, ai_attempts and ai_calls (SDD 4.5).
-- Copied exactly from SDD section 4.5. An applied migration is never edited.

CREATE TABLE ai_attempts (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    site_id       BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    kind          TEXT NOT NULL CHECK (kind IN ('setup','repair')),
    state         TEXT NOT NULL DEFAULT 'running'
        CHECK (state IN ('running','succeeded','failed','stopped_at_cap')),
    max_cost_usd  NUMERIC(10,4) NOT NULL,
    calls         INTEGER NOT NULL DEFAULT 0,
    fetches       INTEGER NOT NULL DEFAULT 0,
    hint          TEXT,
    requested_by  TEXT NOT NULL,
    report        JSONB,
    recipe_id     BIGINT REFERENCES recipes(id) ON DELETE SET NULL,
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ
);

CREATE TABLE ai_calls (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    attempt_id     BIGINT NOT NULL REFERENCES ai_attempts(id) ON DELETE CASCADE,
    site_id        BIGINT NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    purpose        TEXT NOT NULL,
    provider       TEXT NOT NULL,
    model          TEXT NOT NULL,
    input_tokens   INTEGER,
    output_tokens  INTEGER,
    reserved_usd   NUMERIC(10,4) NOT NULL,
    cost_usd       NUMERIC(10,4),
    status         TEXT NOT NULL DEFAULT 'reserved'
        CHECK (status IN ('reserved','settled','failed','uncertain')),
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ai_calls_created ON ai_calls (created_at);
CREATE INDEX ai_calls_site_created ON ai_calls (site_id, created_at);
