# Job Scraper · Software design (SDD)

Version 1.3 · 25 December 2026. This document says **how** the scraper is built. [SRD.md](SRD.md) says **what** it must do. [TECH_STACK.md](TECH_STACK.md) lists the tools. Tickets in [tickets/](tickets/README.md) turn this design into small jobs.

When a ticket and this document disagree, this document wins. When this document and the SRD disagree, the SRD wins and this document needs a fix.

- [1. The design in one page](#1-the-design-in-one-page)
- [2. Parts of the system](#2-parts-of-the-system)
- [3. Folder layout](#3-folder-layout)
- [4. Data model](#4-data-model)
- [5. Recipe format](#5-recipe-format)
- [6. Fetching pages safely](#6-fetching-pages-safely)
- [7. The engine](#7-the-engine)
- [8. A collection run](#8-a-collection-run)
- [9. Filtering and delivery](#9-filtering-and-delivery)
- [10. Service interface](#10-service-interface)
- [11. Background work](#11-background-work)
- [12. Set-up of a new site](#12-set-up-of-a-new-site)
- [13. Life cycle rules for the pilot](#13-life-cycle-rules-for-the-pilot)
- [14. Repair and recipe versions](#14-repair-and-recipe-versions)
- [15. Status, cost and health](#15-status-cost-and-health)
- [16. Settings](#16-settings)
- [17. Logs and scrubbing](#17-logs-and-scrubbing)
- [18. Testing](#18-testing)
- [19. Deployment](#19-deployment)
- [20. Where each requirement is met](#20-where-each-requirement-is-met)
- [21. Design decisions](#21-design-decisions)

## 1. The design in one page

The scraper is one small Python service with its own database. It has three jobs.

1. **Set-up, once per site.** Work out how to read a careers site, and save the answer as a *recipe*. A recipe is data, never code. A person or the AI writes it. A user checks sample jobs before it goes live.
2. **Collection, on a schedule.** A shared *engine* follows the recipe: fetch the job list, fetch new job pages, and track each vacancy as new, changed or closed. No AI is used here.
3. **Delivery, on request.** Job Engine asks for each user's matching vacancies. The scraper filters loosely by the criteria that user chose to share, and reports what it held back.

Five rules shape every part of the design.

| Rule | Meaning in the code |
| --- | --- |
| Recipes are data | The engine reads a typed recipe. Nothing a website or an AI writes is ever executed |
| Every request goes through one door | Only `src/fetch.py` talks to websites. It checks the address, the host, robots.txt, the speed and the size |
| No AI on a schedule | `src/llm.py` is imported only by set-up and repair code. Collection code never imports it |
| The scraper holds no personal data | It knows an owner only as an opaque id, plus the search criteria that owner shared |
| Job Engine stays the judge | The scraper cleans text and filters loosely. Job Engine decides identity, eligibility and rating |

## 2. Parts of the system

```mermaid
flowchart TD
    JE["Job Engine<br/>(the only caller)"] -->|"HTTP, service token"| API["API<br/>src/api.py"]
    API --> DB[("PostgreSQL<br/>database job_scraper")]
    API -->|"adds a task"| DB
    Worker["Worker and scheduler<br/>src/worker.py"] <-->|"claims tasks"| DB
    Worker --> Collect["Collection<br/>src/collect.py"]
    Worker --> Setup["Set-up and repair<br/>src/setup_flow.py"]
    Collect --> Engine["Engine<br/>src/engine.py"]
    Setup --> Engine
    Setup --> LLM["AI gateway<br/>src/llm.py + src/budget.py"]
    Engine --> Fetch["Safe fetcher<br/>src/fetch.py"]
    Fetch -->|"GET only"| Sites["Careers sites"]
    LLM --> Provider["AI provider"]
```

| Part | File | Job |
| --- | --- | --- |
| API | `src/api.py`, `src/auth.py`, `src/api_models.py` | Checks the service token, validates input, reads and writes the database, adds tasks. It never fetches a website itself |
| Worker | `src/worker.py`, `src/tasks.py`, `src/scheduler.py` | Claims tasks from the database and runs them. Two at most at a time |
| Collection | `src/collect.py`, `src/runs.py`, `src/vacancies.py`, `src/identity.py`, `src/sample.py`, `src/page_store.py` | Runs one site: list pass, detail pass, outcome, vacancy updates. Also sample runs and recorded pages |
| Engine | `src/engine.py`, `src/extract.py`, `src/structured.py`, `src/textclean.py`, `src/jsonpath.py` | Replays a recipe against pages. Pure logic over a fetcher |
| Safe fetcher | `src/fetch.py`, `src/netguard.py`, `src/robots.py`, `src/budget_run.py` | The only code that opens a connection to a website, and the per-run limits |
| Matching | `src/matching.py` | Decides whether a vacancy matches a watch's shared criteria |
| Set-up and repair | `src/assess.py`, `src/platforms.py`, `src/plain_setup.py`, `src/ai_setup.py`, `src/ai_policy.py`, `src/ai_prompt.py`, `src/page_view.py`, `src/validate.py`, `src/setup_flow.py`, `src/repair.py` | Works out a recipe for a site, and checks it |
| AI gateway | `src/llm.py`, `src/budget.py` | The only code that calls an AI provider. Checks the budget first |
| Storage helpers | `src/db.py`, `src/migrate.py`, `src/sites.py`, `src/recipes.py`, `src/recipe_io.py` | Database access with hand-written SQL, and recipe files |
| Upkeep | `src/scheduler.py`, `src/retention.py`, `src/status.py`, `src/replay.py` | Scheduling, clean-up, status and health, and replay of recorded pages |
| Shapes | `src/models.py`, `src/api_models.py`, `src/config.py`, `src/logsafe.py` | Pydantic models, enums, settings and scrubbed logging |
| Operator tools | `src/cli.py` | Commands for the owner: add a site, load a recipe, collect, pull |

The API and the worker are one program. The worker runs as threads inside the service. `uv run python -m src.worker` can also run it alone.

## 3. Folder layout

The layout copies Job Engine: flat modules in `src/`, numbered SQL files, `verify_*.py` scripts at the top.

```text
scrapper-ai/
├── AGENTS.md              rules every agent follows
├── CLAUDE.md              points to AGENTS.md
├── PROJECT_SPEC.md        goal, scope, milestones and their state
├── README.md              how to run it
├── pyproject.toml         dependencies (uv)
├── .env.example           every setting, with no secrets
├── docker-compose.yml     optional local PostgreSQL
├── Dockerfile             container image for the service (added in T-608, files only)
├── deploy/                database login and memory-limit files (added in T-608)
├── .github/workflows/     checks.yml: tests and lint on every push
├── db/migrations/         0001_core.sql, 0002_ai.sql, ...
├── src/                   the service (see section 2)
├── recipes/               hand-written recipes, one YAML file per site
├── data/fixtures/         hand-made test pages (never copies of real sites)
├── tests/                 pytest unit tests, one file per module
├── verify_s1.py           end-to-end check for stage S1 (later: verify_s2.py, verify_r1.py)
├── experiments/           stage S0 scripts; not part of the service
└── docs/                  SRD, SDD, tech stack, assumptions, tickets
```

Rules for the layout:

- Imports look like `from src.fetch import LiveFetcher`. Commands look like `uv run python -m src.migrate`.
- One module, one job. A module stays under about 300 lines. If it grows past that, split it in its own ticket.
- Classes are used only for Pydantic models and for objects that hold real state (the fetcher, the run budget, the worker). Everything else is a plain function.
- Code is synchronous. The worker uses threads. Nothing uses `async`.

## 4. Data model

The scraper has its own database, `job_scraper`, and its own login. It cannot read Job Engine's database (SEC-5).

### 4.1 Tables

| Table | One row is | Key columns |
| --- | --- | --- |
| `sites` | One careers site, shared by all users who watch it | `url` (unique), `state`, `allowed_hosts`, `interval_seconds`, `next_run_at`, `stopped` |
| `watches` | One owner's interest in one site | `site_id`, `owner_id`, `criteria`, `status` |
| `recipes` | One version of a site's recipe | `site_id`, `version`, `state`, `origin`, `body`, `proven`, `sample` |
| `runs` | One collection or sample run | `outcome`, `reason`, `complete`, counts |
| `vacancies` | One job on one site | `vacancy_key`, `status`, `first_seen`, `last_seen`, `change_seq` |
| `tasks` | One piece of background work | `kind`, `state`, `run_after`, `lease_until` |
| `recorded_pages` | A saved page for an approved recipe | `recipe_id`, `url_hash`, `body` |
| `fetch_counters` | Requests made to a site on one day | `site_id`, `day`, `requests` |
| `robots_cache` | A host's robots.txt, kept for 24 hours | `host`, `fetched_at`, `body` |
| `service_state` | Service-wide switches | `stop_all`, `worker_heartbeat` |
| `ai_attempts` | One AI set-up or repair attempt | `max_cost_usd`, `spent_usd`, `calls`, `fetches` |
| `ai_calls` | One AI call and its cost | `model`, tokens, `reserved_usd`, `cost_usd` |

### 4.2 Fixed word lists

These lists are used in the database, the models and the interface. Spell them exactly like this.

| List | Values |
| --- | --- |
| Site state | `registered`, `setting_up`, `awaiting_approval`, `active`, `needs_attention`, `paused`, `unsupported`, `retired` |
| Watch status | `active`, `paused` |
| Recipe state | `proposed`, `active`, `superseded`, `rejected` |
| Recipe origin | `hand`, `plain`, `ai` |
| Run kind | `collect`, `sample` |
| Outcome | `results`, `successful_empty`, `skipped`, `authentication_error`, `partial_coverage`, `total_failure` |
| Reason | `none`, `blocked`, `robots_disallowed`, `structure_changed`, `timed_out`, `rate_limited`, `validation_failed`, `unsupported`, `limit_reached`, `kill_switch`, `site_error` |
| Completeness | `verified`, `unverified` |
| Key strength | `strong`, `medium`, `weak` |
| Detail state | `full`, `listed_only`, `incomplete` |
| Vacancy status | `open`, `closed` |
| Vacancy event | `new`, `changed`, `closed`, `reopened` |
| Task kind | `assess`, `sample`, `collect`, `setup`, `repair`, `retention` |
| Task state | `queued`, `running`, `done`, `failed` |

The six outcomes are Job Engine's own list. The reasons add detail. Three reasons are new in this design: `limit_reached` (the run hit its own limit), `kill_switch` (collection was stopped) and `site_error` (the site answered with a server error).

### 4.3 Site states

```mermaid
stateDiagram-v2
    [*] --> registered
    registered --> unsupported: assessment says no
    registered --> setting_up: set-up starts
    registered --> awaiting_approval: a recipe is loaded by hand
    setting_up --> awaiting_approval: a recipe passes its checks
    setting_up --> registered: set-up stops without a recipe
    awaiting_approval --> active: the user approves the sample
    awaiting_approval --> registered: the user rejects it and no recipe is active
    active --> needs_attention: three failed runs in a row
    needs_attention --> active: a run succeeds or a repair is approved
    active --> paused: no active watch is left
    paused --> active: a watch resumes
    active --> retired: the last watch is removed
```

Collection runs only for a site that is `active` or `needs_attention`, has at least one active watch, and is not stopped.

### 4.4 Migration 0001

`db/migrations/0001_core.sql` holds every table except the two AI tables. It already has the columns the pilot needs, so later tickets add no columns.

```sql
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
```

Notes on the columns:

- Dates from a site (`posted_at`, `source_updated_at`, `closes_at`) are stored as ISO text such as `2026-12-19` or `2026-12-19T08:30:00+01:00`. A value that cannot be read as a date is stored as empty. Nothing is guessed.
- `change_seq` is the delivery order. It gets a new number from `vacancy_change_seq` only when a vacancy becomes deliverable or changes in a way Job Engine must hear about (section 9.3).
- `url_hash` is the SHA-256 of the full requested URL. `url_shown` is the same URL without its query string, for display (SEC-8).

### 4.5 Migration 0002

`db/migrations/0002_ai.sql` arrives with stage S2.

```sql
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
```

## 5. Recipe format

A recipe is one JSON object (YAML on disk for hand-written ones). The engine accepts nothing outside this shape (RCP-1, SEC-6).

### 5.1 Example

```yaml
schema_version: 1
start_urls:
  - https://careers.example.org/search
listing:
  format: html
  item: {css: "tr.job-row"}
  fields:
    - {name: title, css: "a.job-link"}
    - {name: url, css: "a.job-link", attr: href}
    - {name: location, css: "td.location"}
    - {name: posting_id, css: "a.job-link", attr: href, regex: "/job/(\\d+)"}
  pagination: {kind: param, param: startrow, start: 0, step: 25}
  count: {css: "span.total", regex: "(\\d+)"}
  anchors:
    - {css: "table#results"}
  empty_marker: {text: "No jobs match your search"}
detail:
  format: html
  fields:
    - {name: description, css: "div.job-description"}
    - {name: posted_at, css: "meta[itemprop=datePosted]", attr: content}
  structured_data: fallback
limits: {max_pages: 50, max_requests: 800, max_megabytes: 100, max_seconds: 1800}
notes: "Hand-written. List shows 25 jobs per page."
```

### 5.2 Models

These live in `src/models.py`. Every model sets `model_config = ConfigDict(extra="forbid")`.

```python
FieldName = Literal[
    "title", "url", "description", "company", "location", "posting_id",
    "posted_at", "updated_at", "closes_at", "employment_type",
    "work_arrangement", "department", "pay", "language",
]

class Extractor(BaseModel):
    css: str | None = Field(default=None, max_length=300)      # for HTML
    path: str | None = Field(default=None, max_length=200)     # for JSON
    main_text: bool = False                                     # whole-page text
    attr: str | None = Field(default=None, max_length=50)      # read an attribute
    regex: str | None = Field(default=None, max_length=200)    # keep part of the value
    template: str | None = Field(default=None, max_length=300) # build a value around {value}
    date_format: str | None = Field(default=None, max_length=40)  # strptime format

class FieldRule(Extractor):
    name: FieldName

class Marker(BaseModel):
    css: str | None = Field(default=None, max_length=300)
    path: str | None = Field(default=None, max_length=200)
    text: str | None = Field(default=None, max_length=200)

class Pagination(BaseModel):
    kind: Literal["none", "next_link", "param"] = "none"
    next: Extractor | None = None
    param: str | None = Field(default=None, max_length=40)
    start: int = Field(default=1, ge=0, le=100000)
    step: int = Field(default=1, ge=1, le=1000)

class Listing(BaseModel):
    format: Literal["html", "json"]
    item: Extractor
    fields: list[FieldRule] = Field(min_length=2, max_length=14)
    pagination: Pagination = Pagination()
    count: Extractor | None = None
    anchors: list[Marker] = Field(min_length=1, max_length=5)
    empty_marker: Marker | None = None

class Detail(BaseModel):
    format: Literal["html", "json"] = "html"
    url_template: str | None = Field(default=None, max_length=300)
    fields: list[FieldRule] = Field(default_factory=list, max_length=14)
    structured_data: Literal["off", "fallback", "prefer"] = "fallback"
    anchors: list[Marker] = Field(default_factory=list, max_length=5)

class Limits(BaseModel):
    max_pages: int = Field(default=50, ge=1, le=200)
    max_requests: int = Field(default=800, ge=1, le=2000)
    max_megabytes: int = Field(default=100, ge=1, le=500)
    max_seconds: int = Field(default=1800, ge=10, le=3600)

class Recipe(BaseModel):
    schema_version: Literal[1]
    start_urls: list[str] = Field(min_length=1, max_length=5)
    listing: Listing
    detail: Detail | None = None
    limits: Limits = Limits()
    notes: str | None = Field(default=None, max_length=500)
```

### 5.3 Rules the models enforce

| # | Rule |
| --- | --- |
| R1 | An `Extractor` sets exactly one of `css`, `path`, `main_text` |
| R2 | `attr` is allowed only with `css` |
| R3 | `main_text` is allowed only on the detail field named `description` |
| R4 | `regex` must compile with the `regex` library |
| R5 | `template` must contain `{value}` exactly once |
| R6 | `date_format` is allowed only on `posted_at`, `updated_at` and `closes_at` |
| R7 | A `Marker` sets exactly one of `css`, `path`, `text` |
| R8 | In a listing with `format: html`, `item`, fields, `count` and `next` use `css`. With `format: json` they use `path` |
| R9 | `listing.fields` must include `title` and `url`. A field name appears at most once in a list |
| R10 | `pagination.kind = next_link` needs `next`. `kind = param` needs `param` |
| R11 | If `detail` is missing, `listing.fields` must include `description` |
| R12 | `detail.url_template`, when set, contains `{posting_id}` and no other placeholder. `listing.fields` must then include `posting_id` |
| R13 | Every `start_urls` entry starts with `http://` or `https://` |

One more check happens when a recipe is saved for a site: every `start_urls` host and the host of `detail.url_template` must be in that site's `allowed_hosts`.

### 5.4 What each part means

| Part | Meaning |
| --- | --- |
| `item` | Selects each job on a list page. In HTML it is a CSS selector for the row. In JSON it is a path to the array items, such as `$.jobs[*]` |
| Field rule | Reads one value from inside the item (listing) or from the whole page (detail). In HTML the special selector `:self` means the item itself |
| `attr` | Read this attribute instead of the element's text |
| `regex` | Keep the first capture group, or the whole match when there is no group. No match gives an empty value |
| `template` | Put the value into a fixed string, URL-encoded. Used to build a URL from an id |
| `date_format` | Read the value with this format and store it as an ISO date. A value that does not fit becomes empty |
| `pagination: none` | Only the start URLs are read |
| `pagination: next_link` | The `next` extractor gives the next page's URL. Stop when it is missing or already visited |
| `pagination: param` | Add `param=start`, then `start+step`, and so on. Stop when a page has no item, or no item that is new in this run |
| `count` | The site's own total number of jobs, read from the first page |
| `anchors` | Things that must be present on every healthy list page. They prove the page still has the layout the recipe expects |
| `empty_marker` | What the site shows when it has no jobs |
| `structured_data` | Whether to read `JobPosting` data from the detail page. `fallback` fills only missing fields. `prefer` lets it win. `off` ignores it |
| `limits` | Hard stops for one run |

Relative URLs are resolved against the page they came from. The engine sends only `GET` requests.

## 6. Fetching pages safely

Only `src/fetch.py` opens connections to websites. Everything else receives a `Fetcher` object.

### 6.1 Interface

```python
class FetchResult(BaseModel):
    url: str            # final URL after redirects
    status: int
    content_type: str   # lower case, without parameters
    text: str
    bytes_read: int

class FetchError(Exception):
    reason: Reason      # one of the reason values in section 4.2
    detail: str         # scrubbed, at most 300 characters
    status: int | None

class Fetcher(Protocol):
    budget: RunBudget | None     # a run hands its budget to a test fetcher that has none
    def get(self, url: str, accept: Literal["html", "json"] = "html") -> FetchResult: ...

class RunBudget:          # lives in src/budget_run.py
    """Counts pages, requests, bytes and seconds for one run (RCP-6)."""
    def __init__(self, limits: Limits, clock: Callable[[], float] = time.monotonic): ...
    def charge(self, bytes_read: int) -> None: ...     # one request
    def charge_page(self) -> None: ...                 # one list page
    def exhausted(self) -> str | None: ...             # seconds, requests or megabytes used up; names the limit
    def pages_left(self) -> bool: ...                  # the page limit; asked only by the list pass

class LiveFetcher:        # the real one
    def __init__(self, site_id: int, allowed_hosts: list[str], budget: RunBudget, *,
                 settings: Settings | None = None, resolver=None, transport=None,
                 sleep=time.sleep, clock=time.monotonic): ...

class RecordedFetcher:    # for tests and replay; reads saved pages, never the network
    def __init__(self, pages: dict[str, tuple[str, str]], budget: RunBudget | None = None): ...   # url -> (content_type, body)
```

### 6.2 What `LiveFetcher.get` does, in order

| Step | Check | On failure |
| --- | --- | --- |
| 1 | The service-wide stop and the site's stop are both off | `FetchError(kill_switch)` |
| 2 | The run budget is not exhausted | `FetchError(limit_reached)` |
| 3 | The URL uses `http` or `https`, has no user name or password, and uses port 80, 443 or none | `FetchError(validation_failed)` |
| 4 | The host is in `allowed_hosts` (exact match, case ignored) | `FetchError(validation_failed)` |
| 5 | robots.txt for the host allows the path for agent `JobScraper` | `FetchError(robots_disallowed)` |
| 6 | Today's request count for the site is below the daily cap | `FetchError(rate_limited)` |
| 7 | Wait until at least 2 seconds have passed since the last request to this site | — |
| 8 | Look up the host. Every address returned must be public | `FetchError(validation_failed)` |
| 9 | Send the request to the checked address (see 6.3), with redirects off | timeouts give `FetchError(timed_out)` |
| 10 | Read the body in chunks and stop at the size cap | `FetchError(unsupported)` |
| 11 | A redirect (301, 302, 303, 307, 308): take the new URL and start again at step 3. At most 5 times | `FetchError(validation_failed)` |
| 12 | Check the status and the content type (see 6.4) | see 6.4 |
| 13 | Add one to the daily counter and charge the run budget | — |

### 6.3 Connecting only to a checked address

`src/netguard.py` holds the address rules.

- `is_public_ip(ip)` is false for private, loopback, link-local, multicast, reserved and unspecified addresses, for `100.64.0.0/10`, and for an IPv6 address that wraps a non-public IPv4 address.
- `resolve_public(host, port)` looks the host up, checks **every** address, and returns one of them. IPv4 is preferred.
- The request goes to `https://<that address>/path` with the header `Host: <host>` and `extensions={"sni_hostname": host}`. The secure connection is then checked against the host name, not the address.
- A new `httpx.Client` is made for every request. A reused connection would skip the address check.
- An IPv6 address is written in square brackets in the URL.

This closes the gap where a host name answers with a public address during the check and a private one during the request.

### 6.4 Status and content rules

| Response | Result |
| --- | --- |
| 200 with an allowed content type | Success |
| 401 | `FetchError(blocked, status=401)`. The run outcome becomes `authentication_error` |
| 403, 451 | `FetchError(blocked)` |
| 404, 410 | `FetchError(structure_changed)` |
| 429 | `FetchError(rate_limited)` |
| 500 to 599 | `FetchError(site_error)` |
| Any other status | `FetchError(unsupported)` |
| Content type not allowed | `FetchError(unsupported)` |

Allowed content types: `text/html`, `application/xhtml+xml`, `application/json`, `text/plain`, `application/xml`, `text/xml`, and any type ending in `+json`.

The user agent is `JobScraper/<version> (+<SCRAPER_CONTACT>)`. The scraper never sends cookies, logs in, solves a CAPTCHA, uses a proxy or hides what it is (POL-3). It sends `GET` only and never submits a form (SEC-9).

### 6.5 robots.txt

`src/robots.py` parses robots.txt with Python's own `urllib.robotparser`. The file is fetched through the same steps 3, 4 and 8 to 10, and kept in `robots_cache` for 24 hours.

| robots.txt answer | Meaning |
| --- | --- |
| 200 | Use its rules |
| 404 or 410 | Everything is allowed |
| 401 or 403 | Nothing is allowed |
| Any other status, or a timeout | Nothing is allowed for this run |

### 6.6 Retries

Stage S1 does not retry. The pilot stage adds retries inside `LiveFetcher` (COL-8): after the first try, up to three more for `timed_out`, `site_error` and `rate_limited`, waiting 2, 8 and 30 seconds. A `Retry-After` header is obeyed up to 120 seconds. A longer wait ends the request with `rate_limited`. Every try counts as a request.

## 7. The engine

The engine is pure logic. It takes a recipe and a fetcher, and returns plain data. It never touches the database.

```python
class ListedJob(BaseModel):
    fields: dict[str, str]     # field name -> cleaned value; empty values are left out
    page_url: str

class ListResult(BaseModel):
    jobs: list[ListedJob]
    dropped: int = 0           # items with no title or no URL
    pages: int
    site_count: int | None
    anchors_ok: bool
    empty_marker_seen: bool
    stopped_by: Literal["end", "limit", "error"]
    error_reason: Reason | None = None
    error_status: int | None = None
    error_detail: str | None = None

class DetailResult(BaseModel):
    fields: dict[str, str]
    anchors_ok: bool
    error_reason: Reason | None = None
    error_detail: str | None = None

def list_pass(recipe: Recipe, fetcher: Fetcher, budget: RunBudget) -> ListResult: ...
def detail_pass(recipe: Recipe, job: ListedJob, fetcher: Fetcher, budget: RunBudget) -> DetailResult: ...
```

### 7.1 List pass

1. For each start URL, fetch the page. Parse it as HTML or JSON.
2. Check every anchor. If one is missing on the first page, stop with `anchors_ok = False`.
3. On the first page, read `count` if the recipe has one, and note whether `empty_marker` is present.
4. Select the items. For each one, apply every listing field rule.
5. Drop an item that has no `url` or no `title`. Count it; section 8 uses the count.
6. Drop an item whose URL **and** title were both already seen in this run. Two different jobs may share one URL; they are kept, and get a weak key (8.3).
7. Find the next page by the pagination rule. Stop at the end, at a limit, or on an error. The page limit (`max_pages`) ends only the list pass. Job pages can still be read after it, until the requests, megabytes or seconds run out.

A `FetchError` on the first page ends the pass with `stopped_by = "error"` and no jobs. On a later page it ends the pass with the jobs found so far.

### 7.2 Detail pass

1. The detail URL is the job's `url`, or `detail.url_template` filled with its `posting_id`.
2. Fetch and parse the page. Check the detail anchors.
3. Apply each detail field rule.
4. Read structured data if the recipe allows it (7.4), and merge by the `structured_data` setting.
5. Return the merged fields. List-level fields are kept when the detail page gives no value for them.

### 7.3 Reading values (`src/extract.py`)

```python
def parse_document(text: str, fmt: Literal["html", "json"]) -> Any: ...
def select_items(doc: Any, item: Extractor, fmt: str) -> list[Any]: ...
def extract_value(node: Any, rule: Extractor, fmt: str, base_url: str, field: str | None = None) -> str | None: ...
def marker_present(doc: Any, raw_text: str, marker: Marker, fmt: str) -> bool: ...
```

The value steps always run in this order: select, `attr`, `regex`, `template`, `date_format`, clean, cap.

- An HTML element's value is its text with white space collapsed. For the field `description` it is block-aware text from `html_to_text` (7.5).
- A value read from `href` or `src` is made absolute against `base_url` as soon as it is read, before `regex`. A value for the field `url` is resolved once more at the end, which covers JSON values and `template` results.
- A `regex` runs with a 100 ms time limit. A time-out gives an empty value and is counted as a field problem.
- JSON paths support `$`, `.key`, `['key']`, `[0]` and `[*]` only (`src/jsonpath.py`).

### 7.4 Structured data (`src/structured.py`)

Many job pages carry a `JobPosting` block in `<script type="application/ld+json">`. The engine reads it without running any script.

| JobPosting value | Field |
| --- | --- |
| `title` | `title` |
| `description` (HTML) | `description`, turned into text |
| `datePosted` | `posted_at` |
| `validThrough` | `closes_at` |
| `employmentType` | `employment_type` (joined with ", " when it is a list) |
| `hiringOrganization.name` | `company` |
| `jobLocation.address` (locality, region, country) | `location` (joined with ", ") |
| `identifier.value` | `posting_id` |
| `jobLocationType` | `work_arrangement` (the raw value) |

Values are copied, never interpreted. A block that is not valid JSON is ignored.

### 7.5 Text cleaning (`src/textclean.py`)

- `html_to_text(html)` drops `script`, `style` and `noscript`, puts line breaks at block elements and list items, and collapses other white space.
- `clean_text(value, max_chars)` strips control characters, normalises Unicode to NFC, trims, and cuts at `max_chars`.
- A description is cut at 50,000 characters (D5.12).
- With `main_text: true` the description is `trafilatura.extract()` of the whole detail page.

The scraper cleans text and stops there. It does not translate, classify or normalise meaning (D5.11).

## 8. A collection run

`collect_site(site_id, fetcher=None, now=None) -> int` in `src/collect.py` runs one site and returns the run id. A test passes a `RecordedFetcher`. The worker passes nothing and gets a `LiveFetcher`.

### 8.1 Steps

1. Load the site and its active recipe. If the site is stopped, or no recipe is active, record a `skipped` run and return.
2. Create the run row. Create the run budget from the recipe's limits.
3. Run the list pass.
4. Give each listed job a vacancy key (8.3) and a list fingerprint (8.4).
5. Decide the outcome so far (8.2). If the list pass failed, finish the run here.
6. Choose which jobs need a detail fetch (8.5), and run the detail pass for each until the budget ends.
7. Apply the results to `vacancies` in one database transaction (8.6). Then finish the run row and update the site row in a second, short transaction. If the service dies between the two, the run row stays unfinished and the task is run again; applying the same results twice changes nothing.

No database transaction is open while pages are being fetched.

### 8.2 Outcome

`decide_outcome` in `src/runs.py` is a pure function. The first matching row wins.

| # | Situation | Outcome | Reason | Complete |
| --- | --- | --- | --- | --- |
| 1 | The site or the service is stopped | `skipped` | `kill_switch` | no |
| 2 | The site has no active recipe | `skipped` | `none` | no |
| 3 | No jobs, and the first page failed with status 401 | `authentication_error` | `blocked` | no |
| 4 | No jobs, and an anchor is missing on the first page | `total_failure` | `structure_changed` | no |
| 5 | No jobs, and the first page failed in any other way | `total_failure` | the fetch error's reason | no |
| 6 | No jobs, and the list pass stopped at one of its own limits | `total_failure` | `limit_reached` | no |
| 7 | No jobs, but items were found that had no title or no URL | `total_failure` | `structure_changed` | no |
| 8 | No jobs, anchors present, and the recipe has an empty marker that is **not** on the page | `total_failure` | `structure_changed` | no |
| 9 | No jobs, anchors present (and the empty marker is present or not defined) | `successful_empty` | `none` | yes |
| 10 | Jobs found, but the list pass stopped on an error or a limit | `partial_coverage` | that error's reason, or `limit_reached` | no |
| 11 | Jobs found, the site's count is known, and the two differ by more than `max(2, 2%)` | `partial_coverage` | `validation_failed` | no |
| 12 | Jobs found, no count, and fewer than half of the last complete run that had 10 or more | `partial_coverage` | `validation_failed` | no |
| 13 | Jobs found, the list pass is whole, but some detail pages were not fetched because a limit was hit | `partial_coverage` | `limit_reached` | yes |
| 14 | Jobs found, everything fetched | `results` | `none` | yes |

"Seen" is the number of jobs found plus the dropped items. Completeness is `verified` when the site's count is known and equals the number seen. Otherwise it is `unverified`. Rows 1 to 8 have no completeness.

"Complete" means the list pass can be trusted to show every open job. Only complete runs may count a vacancy as missing (13.2).

### 8.3 Vacancy key (`src/identity.py`)

```python
def canonical_url(url: str) -> str: ...
def assign_keys(jobs: list[dict[str, str]]) -> list[tuple[str, KeyStrength]]: ...   # one (key, strength) per job
def list_fingerprint(fields: dict[str, str]) -> str: ...
def normalize_site_url(url: str) -> str: ...
```

Keys are given to a whole list at once, because rule 3 needs to see the other jobs.

| Order | When | Key | Strength |
| --- | --- | --- | --- |
| 1 | The job has a `posting_id` | `id:<posting_id>` | `strong` |
| 2 | Otherwise | `url:<canonical URL>` | `medium` |
| 3 | No `posting_id`, and the canonical URL is shared by several jobs on the list | `weak:<sha256 of title, location and URL>` | `weak` |

`canonical_url` lower-cases the scheme and host, removes the fragment, removes tracking parameters (`utm_*`, `gclid`, `fbclid`, `ref`, `source`, `src`), sorts the remaining parameters, and removes a trailing slash from the path.

### 8.4 List fingerprint

The fingerprint is the SHA-256 of the job's list-level fields, sorted by name. If a known vacancy's fingerprint changes, its detail page is fetched again.

### 8.5 Which details to fetch

A job needs a detail fetch when any of these is true:

- it is new,
- its list fingerprint changed,
- its `detail_state` is `incomplete` or `listed_only` and it now qualifies,
- its `detail_fetched_at` is older than 7 days (pilot stage, COL-7; at most 50 such jobs per run, oldest first). These come last. If the budget ends before them, they wait for the next run and the run is not marked as partial.

**Size rule (DEL-2).** If the list pass saw 300 jobs or fewer, every job qualifies. Above 300, a job qualifies only if its title could match at least one active watch: a role keyword of that watch appears in the title, and no excluded title keyword does. A watch with no role keywords makes every job qualify. A job that does not qualify is stored as `listed_only`.

If a recipe has no `detail` part, nothing is fetched and the list fields are the vacancy.

### 8.6 Applying results

`apply_run_results` in `src/vacancies.py` runs inside one transaction. It first takes `pg_advisory_xact_lock(724100)`, so that `change_seq` numbers are handed out in commit order.

| Case | What happens | New `change_seq`? |
| --- | --- | --- |
| A key not seen before | Insert. `first_seen = last_seen = now`. `last_event = new`. `present_at_setup` is true when the site has had no complete run before this one | yes |
| A known vacancy, nothing changed | `last_seen = now`, `missed_runs = 0` | no |
| A known vacancy becomes `full` for the first time | Store the detail fields. `last_event = new` | yes |
| Pilot stage: a watched field changed | See 13.1 | yes |
| Pilot stage: missing from a complete run | See 13.2 | when it closes |

A vacancy is `full` when it has a title, a URL and a description of at least 200 characters. A fetched job with a shorter or missing description is `incomplete`: it is held back and counted (VAC-4).

The company is the site's `company` field when present, otherwise the site's `name`.

## 9. Filtering and delivery

### 9.1 Shared criteria

```python
class Criteria(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role_keywords: list[str] = []
    excluded_title_keywords: list[str] = []
    locations: list[str] = []
    remote: bool | None = None
    employment_types: list[str] = []
    seniority: list[str] = []
    languages: list[str] = []
```

Each list holds at most 50 entries of at most 80 characters. The user decides in Job Engine which of these a watch shares (DEL-1). An empty `Criteria` shares nothing and receives every vacancy.

### 9.2 The loose filter (`src/matching.py`)

```python
def fold(text: str) -> str: ...                     # lower case, accents removed
def contains_keyword(text: str, keyword: str) -> bool: ...   # whole-word match on folded text
def title_could_match(criteria: Criteria, title: str) -> bool: ...
def matches(criteria: Criteria, title: str, description: str | None,
            location: str | None, employment_type: str | None,
            work_arrangement: str | None) -> bool: ...
```

A vacancy matches when all four checks pass.

| # | Check | Passes when |
| --- | --- | --- |
| 1 | Role | `role_keywords` is empty, or one keyword appears in the title or the description |
| 2 | Excluded titles | No `excluded_title_keywords` entry appears in the title |
| 3 | Location | `locations` is empty, or the vacancy has no location, or one entry appears in the location, or `remote` is true and the location or work arrangement mentions remote work |
| 4 | Employment type | `employment_types` is empty, or the vacancy has no employment type, or one entry appears in it |

"Mentions remote work" means one of: `remote`, `home office`, `homeoffice`, `work from home`, `telecommute`.

`seniority` and `languages` are stored and returned to Job Engine, but the scraper does not filter on them. Job Engine's own gates do. The filter only ever errs towards sending more.

### 9.3 Pulling (`pull` in `src/vacancies.py`)

Job Engine pulls one watch at a time and keeps one cursor per watch.

```python
def pull(watch_id: int, owner_id: str, cursor: int, limit: int = 200) -> PullResult: ...
```

1. Check that the watch belongs to `owner_id`. If not, the answer is "not found".
2. Read up to `limit` vacancies of the watch's site with `change_seq > cursor`, in `change_seq` order.
3. Keep a vacancy when it is `full` and matches the watch's criteria. An open one is sent with its `last_event`. A closed one is sent with event `closed`.
4. The new cursor is the highest `change_seq` that was read, kept or not.
5. Add the coverage counts and the site's last run.

Coverage counts are taken over the site's open vacancies:

| Count | Meaning |
| --- | --- |
| `collected` | Open vacancies that are `full` or `listed_only` |
| `matched` | Open, `full`, and matching the watch |
| `held_back` | `collected` minus `matched` |
| `incomplete` | Open vacancies that are `incomplete` |

So `matched + held_back = collected` always holds (DEL-4).

Rules for the caller:

- A repeated pull with the same cursor is safe. It returns the same vacancies again, plus any newer ones (DEL-5).
- A new watch starts at cursor 0.
- When a watch's criteria change, Job Engine resets that watch's cursor to 0. Vacancies that were held back can then arrive.
- Job Engine recognises a vacancy by `site_id` and `vacancy_key`.

## 10. Service interface

All calls are JSON over HTTP on a private network. The path starts with `/v1`. Every call except `GET /health` needs the header `Authorization: Bearer <service token>` (SEC-7).

`SCRAPER_SERVICE_TOKENS` holds one or two tokens, separated by a comma. Two tokens allow a change without downtime: add the new one, switch Job Engine, remove the old one. Tokens are compared with `hmac.compare_digest`.

A call that names an `owner_id` is answered only if that owner has a watch on the site. Otherwise the answer is 404 (SEC-13). A watch of any status counts, also a paused one.

**Owners and roles.** The scraper has no roles. Job Engine uses one owner id for the platform's admins and one for each profile (SRD decision O5), and the scraper treats them all alike. Where this design or a ticket says "the user" for an action on a site, such as approving a sample or starting a repair, Job Engine decides who that is. In release 1 it is an admin.

### 10.1 Calls by stage

| Stage | Method and path | Purpose |
| --- | --- | --- |
| S1 | `GET /health` | The service is up. No token needed |
| S1 | `GET /v1/ping` | The token works |
| S1 | `POST /v1/sites/{site_id}/recipes` | Load a recipe. It becomes `proposed` and a sample task starts |
| S1 | `GET /v1/sites/{site_id}/recipes/{version}` | Read a recipe version, its state, its sample and its checks |
| S1 | `POST /v1/sites/{site_id}/recipes/{version}/decision` | Approve or reject the sample |
| S1 | `POST /v1/sites/{site_id}/collections` | Start a collection now |
| S1 | `GET /v1/tasks/{task_id}` | Read a task's state and result |
| S1 | `GET /v1/runs/{run_id}` | Read a run record |
| S1 | `GET /v1/watches/{watch_id}/vacancies` | Pull vacancies after a cursor |
| S2 | `POST /v1/sites` | Register a careers URL and a watch |
| S2 | `GET /v1/sites/{site_id}/setup` | What a set-up may cost at most, and whether it can start |
| S2 | `POST /v1/sites/{site_id}/setup` | Start an AI set-up with a stated maximum cost |
| S2 | `GET /v1/sites/{site_id}/attempts/{attempt_id}` | Read what a set-up attempt tried and spent |
| R1 | `GET /v1/sites` | List an owner's sites with their status |
| R1 | `GET /v1/sites/{site_id}` | One site's status, last run, recipe versions and cost |
| R1 | `GET /v1/sites/{site_id}/runs` | The site's latest runs |
| R1 | `GET /v1/sites/{site_id}/recipes` | The site's recipe versions |
| R1 | `GET /v1/watches/{watch_id}/held-back` | Titles the filter did not send |
| R1 | `PATCH /v1/watches/{watch_id}` | Change criteria, interval, or pause and resume |
| R1 | `DELETE /v1/watches/{watch_id}` | Remove a watch and its criteria |
| R1 | `DELETE /v1/owners/{owner_id}` | Remove everything held for one owner |
| R1 | `POST /v1/sites/{site_id}/repair` | Start a repair with a stated maximum cost |
| R1 | `POST /v1/sites/{site_id}/recipes/{version}/rollback` | Make an earlier version active again |
| R1 | `POST /v1/sites/{site_id}/stop` and `/resume` | Kill switch for one site |
| R1 | `POST /v1/stop-all` and `/resume-all` | Kill switch for all collection |
| R1 | `GET /v1/costs` | AI cost per site and for the month |
| R1 | `GET /v1/health/full` | Database, worker heartbeat, queue length and switches |

In stage S1 there is no call to create a site or a watch. The owner uses the operator commands in `src/cli.py` for that.

### 10.2 The pull answer

`GET /v1/watches/{watch_id}/vacancies?owner_id=<id>&cursor=<number>&limit=<1..500>`

```json
{
  "cursor": 4812,
  "has_more": false,
  "vacancies": [
    {
      "site_id": 3,
      "vacancy_key": "id:81234",
      "key_strength": "strong",
      "event": "new",
      "status": "open",
      "title": "Working Student Software Development",
      "url": "https://careers.example.org/job/81234",
      "canonical_url": "https://careers.example.org/job/81234",
      "company": "Example Institute",
      "location": "Munich",
      "description": "Plain text, at most 50,000 characters ...",
      "posting_id": "81234",
      "posted_at": "2026-12-17",
      "source_updated_at": null,
      "closes_at": null,
      "employment_type": null,
      "work_arrangement": null,
      "department": null,
      "pay": null,
      "language": null,
      "first_seen": "2026-12-18T06:00:12Z",
      "last_seen": "2026-12-19T06:00:09Z",
      "present_at_setup": false,
      "changed_fields": [],
      "recipe_version": 2
    }
  ],
  "coverage": {"collected": 41, "matched": 6, "held_back": 35, "incomplete": 1},
  "last_run": {
    "run_id": 977,
    "finished_at": "2026-12-19T06:00:40Z",
    "outcome": "results",
    "reason": "none",
    "completeness": "verified",
    "seen_count": 42,
    "site_count": 42
  }
}
```

The other request and response shapes are Pydantic models in `src/api_models.py`. FastAPI publishes them as an OpenAPI file. A copy is kept at `docs/openapi.json`, and a test fails when the code and the copy differ. That file is the contract Job Engine builds against.

### 10.3 Errors

| Status | Meaning |
| --- | --- |
| 400 | The request is not valid. The body lists the fields |
| 401 | The token is missing or wrong |
| 404 | The thing does not exist, or belongs to another owner |
| 409 | The action does not fit the current state, for example a collection is already queued |
| 422 | A recipe breaks the rules of section 5.3. The body lists each broken rule |

Every error body has the same shape: `{"error": "<code>", "message": "<plain sentence>", "details": [...]}`. The codes are `invalid_request`, `unauthorized`, `not_found`, `conflict` and `recipe_invalid`. The built-in FastAPI documentation pages are switched off, so `/health` is the only path that answers without a token. "Not found" and "not yours" give the same answer.

Error bodies never contain page content, tokens, the value that was sent, or another owner's data.

## 11. Background work

### 11.1 Tasks

Slow work never runs inside an HTTP request. The API adds a row to `tasks`, and the worker runs it.

```python
def enqueue(kind: str, site_id: int | None, payload: dict | None = None,
            run_after: datetime | None = None) -> int | None: ...   # None if one is already open
def claim(lease_seconds: int = 1800) -> dict | None: ...
def complete(task_id: int, result: dict) -> None: ...
def fail(task_id: int, error: str) -> None: ...
def release(task_id: int, delay_seconds: int) -> None: ...    # back to the queue, attempt not counted
def requeue_expired() -> int: ...
def open_task(site_id: int, kind: str) -> dict | None: ...
```

- The unique index `tasks_one_open_per_site_kind` allows one open task per site and kind. A second request gets `None`, and the API answers 409.
- `claim` picks the oldest due task with `FOR UPDATE SKIP LOCKED`, and skips a site that already has a running task. It marks the task `running` with a 30-minute lease.
- A task whose lease has passed is put back in the queue, up to three attempts. After that it is `failed`.

### 11.2 Worker

`src/worker.py` runs one worker thread in stage S1, and up to two from the pilot stage on (REL-3). Each one loops: requeue expired tasks, claim a task, run it, mark it done or failed, sleep one second when idle.

Before running a task for a site, the worker takes a PostgreSQL advisory lock on the site id. If another worker holds it, the task goes back to the queue for 60 seconds. One site is therefore never collected twice at once.

Each task kind maps to one function:

| Kind | Function | Stage |
| --- | --- | --- |
| `sample` | `sample_recipe(site_id, version)` in `src/sample.py` | S1 |
| `collect` | `collect_site(site_id)` in `src/collect.py` | S1 |
| `assess` | `run_assessment(site_id)` in `src/setup_flow.py`: assessment, then plain analysis | S2 |
| `setup` | `run_setup(attempt_id)` in `src/setup_flow.py` | S2 |
| `repair` | `run_repair(attempt_id)` in `src/repair.py` | R1 |
| `retention` | `apply_retention()` in `src/retention.py` | R1 |

An exception inside a task is caught by the worker, scrubbed, stored on the task and logged. The worker thread keeps running.

### 11.3 Scheduler

The scheduler arrives with the pilot stage. `tick(now)` in `src/scheduler.py` runs every 30 seconds in the worker.

- It adds a `collect` task for each site that is due: state `active` or `needs_attention`, not stopped, at least one active watch, `next_run_at <= now`, and no open collect task.
- After a run, `next_run_at` is the finish time plus the site's interval. For a site that `needs_attention` it is the finish time plus 24 hours (D6.9).
- A site's interval is the shortest interval any active watch asked for, or 6 hours if none asked. It stays between 1 hour and 7 days (COL-6).
- Once a day it adds a `retention` task.
- It writes `worker_heartbeat` to `service_state` on every tick.

## 12. Set-up of a new site

Set-up tries the cheapest way first and stops as soon as one way works (SET-4).

```mermaid
flowchart TD
    A["Register the URL"] --> B["Assess the site<br/>no AI"]
    B -->|"needs a login or a browser,<br/>or robots.txt says no"| U["Unsupported, with the reason"]
    B --> C["Plain analysis<br/>no AI"]
    C -->|"a recipe passes the checks"| OK["Sample for the user"]
    C -->|"nothing works"| P{"User agrees to<br/>a maximum cost?"}
    P -->|no| W["Wait as registered"]
    P -->|yes| D["AI calls 1 to 5<br/>cheap model"]
    D -->|"a recipe passes"| OK
    D -->|"still failing"| E["AI calls 6 to 8<br/>stronger model, if one is set"]
    E -->|"a recipe passes"| OK
    E -->|"a cap is reached"| R["Stop and report<br/>what was tried"]
    OK --> F["User approves"] --> G["Active"]
```

### 12.1 Registering (`POST /v1/sites`)

1. Normalise the URL (`normalize_site_url`): lower-case scheme and host, no fragment, no tracking parameters, no trailing slash.
2. If a site with that URL exists, add a watch for this owner and return it. The recipe is reused and no approval is needed (REG-5).
3. Otherwise create the site as `registered`, with `allowed_hosts` set to the URL's host plus any `extra_hosts` the user approved. Add the watch and an `assess` task.

### 12.2 Assessment (`src/assess.py`, no AI)

`assess_site` makes one page request. The fetcher makes the robots.txt request itself. It stores an `Assessment` on the site.

| Finding | How it is found |
| --- | --- |
| Reachable | The page answers 200 |
| Allowed | robots.txt allows the path |
| Platform | Known marks in the URL or the page (`src/platforms.py`) |
| Structured job data | A `JobPosting` block on the page |
| Sitemap | `Sitemap:` lines in robots.txt. The addresses are recorded; the files are not fetched |
| Size | The number of job-like links on the page: links on an approved host whose path contains a job word such as `job`, `stelle`, `position` or `vacanc` |
| Needs a login | Status 401, or a password field with no job links |
| Refuses automated readers | Status 403 or 451 |
| Needs a browser | Almost no text in the page body, and scripts present |
| Redirects to another host | The fetcher refused a redirect to a host that is not allowed |

The site becomes `unsupported`, with a plain-language reason, when it needs a login, needs a browser, refuses automated readers, is disallowed, or could not be read (REG-4). A redirect to another host is reported so the user can approve that host and try again. Trying again means registering the same URL again, with the extra host when one is needed: a site that is `registered` or `unsupported` is then assessed once more.

### 12.3 Plain analysis (`src/plain_setup.py`, no AI)

Two strategies build a candidate recipe with no AI call:

1. **Structured list.** The page links to job pages, and those pages carry `JobPosting` data. The recipe selects the links by the path prefix they share, and reads everything else from the structured data.
2. **Platform template.** The assessment names a platform that has a template in `recipes/platforms/`. The template is filled with the site's URL.

Each candidate goes through the checks in 12.5. The first one that passes, with real jobs, becomes a `proposed` recipe with origin `plain`. No platform template ships at first; templates are added from what the site census finds.

### 12.4 AI set-up (`src/ai_setup.py`)

The user must first agree to a maximum cost (SET-3). `POST /v1/sites/{site_id}/setup` carries `max_cost_usd`, which may not exceed the per-attempt cap.

The AI is asked for one small JSON object per call:

```python
class AiStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["fetch_page", "submit_recipe"]
    url: str | None = None
    recipe: Recipe | None = None
    notes: str | None = Field(default=None, max_length=300)
```

The loop is plain Python:

1. Build the prompt from: the instructions, the recipe format, the page views gathered so far, the last check report, and the user's hint.
2. Ask the budget for permission (12.7). If it says no, stop.
3. Call the AI. Record the call.
4. Check the answer with the policy code (12.6).
5. `fetch_page`: fetch the page through the safe fetcher, add its page view, go to 1.
6. `submit_recipe`: run the checks in 12.5. If they pass, save the recipe as `proposed` with origin `ai` and stop. If they fail, keep the report and go to 1.

The loop stops at 8 AI calls, 15 minutes, or the money cap, whichever comes first. After 15 page fetches, further fetch requests are refused. It then writes a report of what it tried (SET-9). Calls 1 to 5 use `LLM_MODEL`. Calls 6 to 8 use `LLM_MODEL_STRONG` if it is set, otherwise `LLM_MODEL` again.

The first call already includes the start page and, when plain analysis found a likely job link, one job page. Many sites need only that one call.

**What the AI sees (`src/page_view.py`).** Never the raw page. `build_page_view` removes scripts, styles, comments, hidden form values and inline event handlers. It keeps tag names, `id`, `class`, `href`, `itemprop`, `datetime` and a short sample of text. It shows three examples of a repeated structure and counts the rest. A view is cut at 30,000 characters. JSON responses get a skeleton with keys, value types and two sample items.

**What the AI never sees (SEC-11).** Keys, tokens, owner ids, search criteria, and data from other sites. `build_prompt` takes only the site's URL, its allowed hosts, page views, the check report and the hint. A test proves that nothing else can reach it.

**Website text is data (SEC-1).** Each page view is wrapped in a marked block (`src/ai_prompt.py`). The marker carries a random value that a page cannot know, so a page cannot close its own block. The instructions say that everything inside is untrusted website content and must never be followed as an instruction. The policy code does not rely on the AI obeying this.

### 12.5 Recipe checks (`src/validate.py`)

```python
class Check(BaseModel):
    name: str
    passed: bool
    detail: str

class ValidationReport(BaseModel):
    passed: bool
    unproven: bool
    checks: list[Check]
    sample: list[dict[str, str]]
    jobs_on_first_page: int
    site_count: int | None
    dropped: int
    full_descriptions: int
    list_pages: int

def validate_recipe(recipe: Recipe, site: dict, fetcher: Fetcher) -> ValidationReport: ...
```

The checks fetch at most 2 list pages and 5 job pages.

| Check | Passes when |
| --- | --- |
| `hosts` | Every start URL and every extracted job URL is on an allowed host |
| `list_page` | The first list page could be read |
| `anchors` | Every anchor is on the first list page |
| `items` | At least one job is found, or the empty marker is on the page |
| `list_fields` | At most 10% of the items lack a title or a URL, and at least 90% of the URLs differ |
| `titles` | No title is longer than 200 characters. With three or more items, at least two titles differ |
| `count` | When the recipe has a count, it reads as a number that is at least the number of items found |
| `pagination` | When the count is larger than page one, a second page exists and brings at least one new job |
| `details` | Of up to 5 sampled jobs, at least 80% have a description of 200 characters or more |

If no job is found but the empty marker is present, the report passes with `unproven = True` (12.8). A check that cannot be judged, for example `titles` on an empty site, is recorded as passed with the note `skipped`. The `sample` holds up to 10 jobs for the user to look at.

### 12.6 Policy code (`src/ai_policy.py`)

Plain code checks every AI answer before anything happens (SEC-10).

| Rule | Refused when |
| --- | --- |
| Known action | `action` is not one of the two |
| Fetch target | The URL is missing, is not `http(s)`, or its host is not in the site's allowed hosts |
| Fetch count | 15 pages were already fetched in this attempt |
| Recipe present | `submit_recipe` has no recipe |
| Recipe hosts | A start URL or the detail template points to a host that is not allowed |

A refusal is not an error. It is written into the next prompt as "that was not allowed, because ...", and it uses up one AI call.

### 12.7 Budget (`src/budget.py`)

Every paid call is bounded before it starts (SEC-12).

```python
def reserve(attempt_id: int, model: str, prompt_chars: int, max_output_tokens: int) -> int: ...
    # returns an ai_calls id, or raises BudgetRefused(which_cap)
def settle(call_id: int, input_tokens: int | None, output_tokens: int | None) -> None: ...
def mark_failed(call_id: int, charged: bool | None) -> None: ...
def month_totals(site_id: int | None = None) -> dict: ...
```

- The estimate is the worst case: `prompt_chars / 3` input tokens plus `max_output_tokens` output tokens, at the model's prices.
- `reserve` takes one advisory lock, adds up this month's `ai_calls`, and refuses if the estimate would pass any of three caps: the attempt's `max_cost_usd`, the site's monthly cap, or the monthly total.
- A call that is `reserved` or `uncertain` counts at its reserved amount. A `settled` call counts at its real cost. A `failed` call counts as zero.
- A model with no price in the settings is refused. An unknown price means no reliable bound.
- A call that fails after the request was sent is marked `uncertain`, because the provider may still charge for it.

`src/llm.py` keeps Job Engine's gateway shape: `generate_structured(prompt, schema, temperature=0.0, *, model=None, max_output_tokens=4000)`. It returns the parsed object and the token counts. No other module imports the provider's SDK.

### 12.8 A site with no jobs today

A recipe written for an empty page has never extracted a real job. It may still go live, marked `proven = false`, so the site is watched.

The first run that finds jobs does not deliver them. It is recorded as `skipped` with reason `validation_failed`. The same recipe is saved again as a new `proposed` version, a sample is taken, and the site becomes `awaiting_approval`. Delivery starts after the user approves that version, which is then `proven = true` (D6.6). If the user rejects it, nothing more is proposed until a new recipe is loaded or a repair is started.

### 12.9 Sample and approval

`sample_recipe(site_id, version)` in `src/sample.py` runs the first list page and up to 10 job pages, and stores the result on the recipe row. The pages it read are saved as recorded pages at once (RCP-7). From stage S2 on it calls `validate_recipe` instead, and stores the report too. A recipe whose checks failed cannot be approved.

The user sees the sample in Job Engine and decides (SET-2):

- **Approve.** The recipe becomes `active`, the earlier active one becomes `superseded`, the site becomes `active`, and a first collection is queued. Approval needs a stored sample.
- **Reject.** The recipe becomes `rejected`, and its recorded pages are deleted. A site that was `awaiting_approval` becomes `active` when it still has a live recipe, otherwise `registered`. A site in any other state stays as it is, so a failing site whose repair proposal is rejected stays `needs_attention`.

The first user to register a site approves it. Users who add the same site later reuse the live recipe.

## 13. Life cycle rules for the pilot

These rules arrive in stage R1. Stage S1 only inserts vacancies and updates `last_seen`.

### 13.1 Changes (VAC-6)

Five fields are watched: `title`, `location`, `employment_type`, `pay`, `closes_at`. When a run reads a different value for one of them, the vacancy is updated, `changed_fields` lists the names, `last_event` becomes `changed`, and the vacancy gets a new `change_seq`.

A field counts as changed only when the old and the new value are both present and differ. A value that appears for the first time, or is missing in one run, is not a change. Only vacancies that were already delivered (`full`) are flagged.

A change in any other field, including the description, is stored quietly.

### 13.2 Closing and return (VAC-7)

After a **complete** run, each open vacancy of the site that was not seen gets `missed_runs + 1`. At 2 it becomes `closed`, with `closed_at`, `last_event = closed` and a new `change_seq`.

A closed vacancy that is seen again becomes `open`, with `last_event = reopened` and a new `change_seq`. An incomplete run changes nothing here.

### 13.3 Failure streak (COL-8, D6.9)

A run with outcome `total_failure` or `authentication_error` adds one to `consecutive_failures`. A `results`, `successful_empty` or `partial_coverage` run resets it to 0. A `skipped` run, and any run stopped by the kill switch, changes nothing.

At 3 the site becomes `needs_attention`. It is then tried once a day, with no AI. One good run makes it `active` again.

### 13.4 Retention (VAC-8, PRV-2)

`apply_retention` runs daily.

| Rule | Action |
| --- | --- |
| Closed for more than 90 days | Empty the description and the other text fields. Keep the key, title, URL and dates. Set `text_removed_at` |
| Closed for more than 12 months | Delete the row |
| A watch is removed | Its row, with its criteria, is deleted |
| An owner is removed | All watches of that owner are deleted. In `ai_attempts`, `hint` is emptied and `requested_by` becomes `removed`. In `recipes`, `decided_by` becomes `removed` |
| A site has no watch left | It becomes `retired` and collection stops |
| A run record is older than 12 months | Delete the row |
| A finished task is older than 30 days | Delete the row |

### 13.5 Kill switch (COL-9)

`sites.stopped` stops one site. `service_state.stop_all` stops everything. The fetcher checks both before every request, so a running collection stops at its next page.

### 13.6 Pause suggestion (COL-10)

`watches.last_match_at` is set whenever a pull delivers a new matching vacancy. A watch that is at least 60 days old and has had no match for 60 days is reported with `suggest_pause = true` in the site status. Nothing is paused automatically.

## 14. Repair and recipe versions

- Every saved recipe gets the next version number for its site. Old versions are kept (RCP-8).
- **Rollback** makes an earlier version `active` again and the current one `superseded`. It needs no sample, because that version was approved before.
- **Repair** is set-up started again by the user (REP-1). The AI also receives the old recipe and the failure evidence: the last run's outcome, reason and scrubbed detail, and a page view of the page as it is now.
- Repair tries plain analysis first, which is free, and then the AI.
- A repaired recipe must pass the checks of 12.5 and one more, the **continuity check**: at least half of the jobs the new recipe reads on its first two list pages must be vacancies the site already has, under the same keys. The check is skipped when fewer than 5 vacancies were open or fewer than 5 jobs were read (REP-2). A failed continuity check goes back to the AI like any other failed check.
- After any engine change, `uv run python -m src.cli replay` replays every live recipe against its recorded pages and compares the result with its stored sample (RCP-7).
- The old recipe stays `active` until the user approves the new sample (REP-3).

## 15. Status, cost and health

| Need | Where it comes from |
| --- | --- |
| A site's state, last outcome, last success and next run (OPS-3) | `sites` and the last row of `runs` |
| Titles a watch held back (DEL-7) | Open vacancies of the site that do not match the watch. Titles and URLs only |
| New jobs since the user's last visit (DEL-8) | Job Engine counts them from its own stored jobs. The scraper supplies `first_seen` |
| Source site, first seen, last seen on a job page (DEL-9) | Fields in the pull answer |
| AI cost per site and month (OPS-4) | Sums over `ai_calls` |
| Failure visible within one interval (REL-2) | The site status shows the last run. A site whose `next_run_at` is more than one interval in the past is reported as `overdue` |
| Health (OPS-5) | `GET /v1/health/full`: database reachable, heartbeat age, queued tasks, oldest queued task, switches |

## 16. Settings

All settings come from the environment. `.env.example` lists every one. `src/config.py` reads them into one `Settings` model.

| Setting | Default | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql:///job_scraper` | The scraper's own database |
| `TEST_DATABASE_URL` | `postgresql:///postgres` | A server where tests may create and drop throwaway databases |
| `SCRAPER_HOST` | `127.0.0.1` | Address the service listens on |
| `SCRAPER_PORT` | `8100` | Port the service listens on |
| `SCRAPER_SERVICE_TOKENS` | none | One or two tokens. Required to start the service |
| `SCRAPER_RUN_WORKER` | `true` | Run the worker inside the service |
| `SCRAPER_WORKERS` | `2` | Worker threads |
| `SCRAPER_CONTACT` | none | A URL or email shown in the user agent. Required for live fetching |
| `SCRAPER_MIN_INTERVAL_SECONDS` | `2.0` | Shortest gap between two requests to one site |
| `SCRAPER_DAILY_REQUEST_CAP` | `2000` | Requests per site per day |
| `SCRAPER_MAX_RESPONSE_BYTES` | `5000000` | Largest response body |
| `SCRAPER_CONNECT_TIMEOUT` | `10` | Seconds |
| `SCRAPER_READ_TIMEOUT` | `20` | Seconds |
| `SCRAPER_MAX_REDIRECTS` | `5` | Redirects followed per request |
| `SCRAPER_SIZE_LIMIT` | `300` | Jobs up to which a site is collected in full |
| `SCRAPER_MIN_DESCRIPTION_CHARS` | `200` | Shortest text that counts as a full description |
| `SCRAPER_MAX_DESCRIPTION_CHARS` | `50000` | Longest stored description |
| `SCRAPER_DEFAULT_INTERVAL_SECONDS` | `21600` | Collection interval when no watch asks for one |
| `LLM_PROVIDER` | `gemini` | AI provider |
| `LLM_MODEL` | `gemini-3.5-flash-lite` | Model for AI calls 1 to 5 |
| `LLM_MODEL_STRONG` | none | Model for AI calls 6 to 8 |
| `GEMINI_API_KEY` | none | The provider key. Never logged, never sent to the AI |
| `LLM_PRICE_INPUT_USD_PER_MTOK` | none | Price per million input tokens for `LLM_MODEL` |
| `LLM_PRICE_OUTPUT_USD_PER_MTOK` | none | Price per million output tokens for `LLM_MODEL` |
| `LLM_STRONG_PRICE_INPUT_USD_PER_MTOK` | none | The same for `LLM_MODEL_STRONG` |
| `LLM_STRONG_PRICE_OUTPUT_USD_PER_MTOK` | none | The same for `LLM_MODEL_STRONG` |
| `AI_CAP_ATTEMPT_USD` | `0.50` | Most one attempt may spend |
| `AI_CAP_SITE_MONTH_USD` | `2.00` | Most one site may spend in a month |
| `AI_CAP_TOTAL_MONTH_USD` | `10.00` | Most the service may spend in a month |
| `AI_MAX_CALLS` | `8` | AI calls per attempt |
| `AI_MAX_FETCHES` | `15` | Pages the AI may ask for per attempt |
| `AI_MAX_SECONDS` | `900` | Time per attempt |
| `AI_MAX_OUTPUT_TOKENS` | `4000` | Output limit per AI call |

The caps, the size limit and the description lengths are working values from the SRD. The experiment stage replaces them with measured ones.

## 17. Logs and scrubbing

`src/logsafe.py` gives every module its logger and one function, `scrub(text)`.

`scrub` removes: the query string of any URL, any `Authorization` header value, anything that looks like a key or token (long runs of letters and digits after `key=`, `token=`, `secret=`, `password=`, or `Bearer `), and email addresses. It cuts the result at 2,000 characters.

Everything that is stored or logged from outside goes through `scrub` first: run details, task errors, fetch error details, AI attempt reports and recorded pages (SEC-8). Logs never contain page bodies, search criteria or prompts.

## 18. Testing

| Kind | Tool | Uses the network? | When it runs |
| --- | --- | --- | --- |
| Unit tests | `pytest`, one file per module in `tests/` | No | On every ticket and in CI |
| Database tests | `pytest` with the `db` fixture | No | On every ticket that touches SQL, and in CI |
| Recorded replay | `RecordedFetcher` over `data/fixtures/` | No | On every engine change (RCP-7) |
| Hostile-page suite | `tests/test_hostile.py` | No | On every change to fetch, engine or AI code |
| Contract test | Compares the app's OpenAPI with `docs/openapi.json` | No | On every API change |
| Stage scripts | `verify_s1.py`, `verify_s2.py`, `verify_r1.py` | No | Before a stage is called done, and in CI |
| Import rules | `tests/test_import_rules.py` | No | On every change: only `src/fetch.py` uses `httpx`, only `src/llm.py` uses the AI SDK, and only set-up and repair import `src/llm.py` |
| Live smoke checks | `pytest -m live` | Yes, public sites only | By hand, within the rules of AGENTS.md |
| Paid AI checks | `pytest -m paid` | Yes, costs money | Only by the owner |

Rules for tests:

- The `db` fixture creates a new database named `job_scraper_test_<random>` on `TEST_DATABASE_URL`, applies the migrations, and drops it afterwards. It refuses any name that does not start with `job_scraper_test_`.
- Tests never use `DATABASE_URL`. No test touches Job Engine's database or real profiles.
- Fixture pages in `data/fixtures/` are written by hand to look like real layouts. Pages copied from real sites are never committed. Real recorded pages live only in the database or in the git-ignored folder `data/recorded/`.
- `live` and `paid` tests are skipped unless asked for by name.
- The hostile-page suite covers: text in a page that tells the reader to do something, a redirect to a private address, a host name that resolves to a private address, a response that never ends, a response larger than the cap, a wrong content type, and a recipe pattern built to run forever.

## 19. Deployment

The scraper is one more container in Job Engine's Compose project (D7.22). It is built in the pilot stage. Until then it runs on a laptop with `uv run uvicorn src.api:app --host 127.0.0.1 --port 8100`.

| Item | Design |
| --- | --- |
| Image | `python:3.12-slim` with `uv`, the locked dependencies and `src/`. Development tools are not installed |
| Process | `uvicorn src.api:app`, one process, worker threads inside |
| Network | Joins the private network that Job Engine's API is on. No published port. Not reachable from the internet (SEC-7) |
| Database | Database `job_scraper` and login `job_scraper` on the shared PostgreSQL server. The login has no rights on Job Engine's database (SEC-5) |
| Memory | A 512 MB limit on the container (REL-4) |
| Migrations | Applied once at start-up by the service, the same way Job Engine does it |
| Secrets | Passed as environment variables by the host. Never baked into the image |
| Outbound | The container may reach the internet for careers sites and the AI provider. The fetcher's address rules keep it away from the host's own network |

`db/bootstrap.sql` holds the three statements an operator runs once to create the login and the database. The password is a placeholder.

No part of this design needs a cloud service. The choice of host belongs to Job Engine's own planning.

## 20. Where each requirement is met

| Requirements | Section |
| --- | --- |
| REG-1 to REG-6 | 12.1, 12.2, 13.4 |
| SET-1 to SET-10 | 12.3 to 12.9 |
| RCP-1 to RCP-8 | 5, 7, 12.9, 14 |
| COL-1 to COL-10 | 8, 6.6, 11.3, 13.3, 13.5, 13.6 |
| VAC-1 to VAC-8 | 8.3, 8.6, 13.1, 13.2, 13.4 |
| DEL-1 to DEL-9 | 8.5, 9, 15 |
| REP-1 to REP-3 | 14 |
| OPS-1 to OPS-5 | 10, 15, 17 |
| SEC-1 to SEC-13 | 6, 10, 12.4, 12.6, 12.7, 17, 19 |
| POL-1 to POL-3 | 6.2, 6.4, 6.5 |
| REL-1 to REL-4 | 1, 11.2, 15, 19 |
| PRV-1, PRV-2 | 4, 13.4 |
| CST-1 | 12.7, 16 |

The ticket index in [tickets/README.md](tickets/README.md) maps each requirement to the ticket that builds it.

## 21. Design decisions

Each decision lists the options that were weighed and why one won. The test for every pick was the same as in the SRD: it serves the goal, it stays close to Job Engine, and it costs least.

| # | Question | Options weighed | Pick | Why |
| --- | --- | --- | --- | --- |
| X1 | How is the code laid out? | A nested package, flat modules in `src/` | Flat modules in `src/` | It is Job Engine's layout, and small modules suit small tickets |
| X2 | How many programs run? | API and worker as two programs, one program with worker threads | One program. The worker can also run alone | One container to run and watch. The task table keeps it safe if a second copy starts |
| X3 | How are a recipe's fields written? | A map from name to rule, a list of named rules | A list of named rules | Lists of objects are easy for people in YAML and for an AI in JSON |
| X4 | Which request methods may a recipe use? | GET and POST, GET only | GET only | The scraper submits no forms (SEC-9). A site that needs POST is reported as unsupported |
| X5 | How is a connection pinned to a checked address? | A custom transport, the address in the URL with the host name for the secure check | The address in the URL, with `Host` and `sni_hostname` | It was tried on Job Engine's `httpx` version and works with a few lines |
| X6 | What does a pull cover? | All of an owner's sites with one cursor, one watch with its own cursor | One watch with its own cursor | A new watch on an old site would otherwise miss every job below the owner's cursor |
| X7 | How are delivery numbers kept in order? | A plain sequence, a sequence taken under one lock | Under one lock | Two runs finishing together could otherwise make a pull skip a job |
| X8 | When are columns added? | A migration per stage, all pilot columns in the first migration | All in the first migration, AI tables in the second | Fewer schema changes for small tickets to get wrong |
| X9 | Which pattern library? | Python `re`, `regex` with a time limit | `regex` with a 100 ms limit | A pattern written by an AI must not be able to hang a run |
| X10 | Which hosts count as allowed? | Any sub-domain of the site, exact host names | Exact host names | It is the narrowest rule. A redirect to another host is shown to the user to approve |
| X11 | How exact must the count match be? | Exact, within a tolerance | Exact for `verified`. Within `max(2, 2%)` still counts as results | Sites change while a run is in progress |
| X12 | What is a sudden drop? | Any drop, below half | Below half of the last complete run that had 10 or more | Small sites move a lot. Half is a clear signal on larger ones |
| X13 | What is a full description? | Any text, 200 characters or more | 200 characters or more | Shorter texts are teasers, and rating needs the real text |
| X14 | Does the scraper filter on seniority and languages? | Yes with keyword lists, no | No. They are stored and passed on | Reading them needs interpretation, which belongs to Job Engine (D5.11) |
| X15 | Whose interval wins on a shared site? | The first watcher's, the shortest asked | The shortest asked | Nobody gets jobs later than they asked for |
| X16 | How big is a sample? | The whole site, one list page and up to 10 jobs | One list page and up to 10 jobs | Enough for a person to judge, and gentle on the site |
| X17 | How are recorded pages keyed? | By the full URL, by a hash of it | By hash, with the URL shown without its query | Replay needs the exact URL. Display must not show query strings (SEC-8) |
| X18 | Are the SRD's reason codes enough? | Keep seven, add three | Add `limit_reached`, `kill_switch`, `site_error` | The seven had no honest name for these three cases |
| X19 | How do 8 AI calls split between models? | All cheap, all strong, cheap first | Calls 1 to 5 cheap, 6 to 8 strong if one is set | Cost follows difficulty, and the total stays capped |
| X20 | How is a repaired recipe checked against the past? | Old recorded pages, the vacancies known before | Half of the jobs the new recipe reads must be vacancies already known | Old pages show the old layout, which the repair is meant to leave behind. Comparing what is read now keeps the check to two list pages |
| X21 | How are a site's dates stored? | As database dates, as ISO text | As ISO text | Some sites give a day, some a time. Text keeps exactly what was given |
| X22 | Is a closed vacancy delivered? | No, yes as an event | Yes, as a `closed` event | Job Engine can stop showing a job that is gone |
| X23 | How is AI spending bounded? | Check after each call, reserve the worst case before | Reserve before, settle after | The cap must hold even when two attempts run together |
| X24 | When is a site "already known"? | Same host, same normalised URL | Same normalised URL | One host can carry several companies' job lists |
| X25 | Who approves a shared site's recipe? | Every watcher, the first one | The first one | Later watchers reuse a recipe that is already live |
| X26 | How are tests run? | Stage scripts only, `pytest` plus stage scripts | `pytest` plus stage scripts | A ticket needs a small check of its own. Stage scripts keep Job Engine's habit |
| X27 | Where does the service listen? | A public port, the local address | `127.0.0.1:8100`, and no published port in Compose | Only Job Engine may reach it |
| X28 | How long is a task lease? | 5 minutes, 30 minutes | 30 minutes, three attempts | The longest run is 30 minutes |
| X29 | Is a changed description an event? | Yes, no | No. Only the five watched fields are | It follows the SRD (D5.5). The pilot will show whether it is missed |
| X30 | May real pages be saved in git as fixtures? | Yes, no | No. Fixtures are hand-made look-alikes | Copying a site's pages into a public repository is not ours to do |
| X31 | How many requests does an assessment make? | Up to four with sitemap files, one page | One page. Sitemap addresses are only recorded | It is the gentlest look that still answers "can we read this site" |
| X32 | How does an unproven recipe get confirmed? | Flip a flag after a look, save it again as a new version with a fresh sample | A new version with a fresh sample | Approval then works exactly as for any other recipe, and the history shows it |
| X33 | When is a field "changed"? | Any difference, only when both values are present | Only when both values are present and differ | A value that is missing in one run would otherwise flap between runs |
| X34 | What do skipped and stopped runs do to the failure count? | Count as failures, reset it, change nothing | Change nothing | The operator stopped them. They say nothing about the site |
| X35 | What may a site's test pages contain? | Copies of real pages, hand-made look-alikes | Hand-made look-alikes with invented jobs | Same reason as X30, and tests stay stable when a real site changes |
| X36 | Where do owner ids live? | Wherever handy, three known columns | Only `watches.owner_id`, `ai_attempts.requested_by` and `recipes.decided_by` | Removing an owner must be complete, and a test can then prove it |
| X37 | What does the page limit stop? | The whole run, only the list pass | Only the list pass | A sample reads one list page on purpose and must still read its job pages. A run that reached its last allowed list page should still read the jobs it found |
| X38 | Which pages are saved with a recipe? | Every page the task fetched, only the pages its passing checks read | Only the pages the passing checks read | Replay must see exactly what the sample saw. Pages from failed tries would fill the 12-page limit first |
| X39 | Where does a site go when set-up ends without a recipe? | `needs_attention`, back to `registered` | Back to `registered`, with the reason | The user can simply start again, with a hint or a larger budget. `needs_attention` is kept for a site that worked before |
| X40 | How does a user try again on an unsupported site, or after a redirect to another host? | A new route, registering the same URL again | Registering again, with the extra host when needed | No new route. It works only while the site has no working recipe |
| X41 | What happens to a failing site when its repair proposal is rejected? | It becomes `active`, it stays as it was | It stays `needs_attention` | Rejecting a proposal fixes nothing, so the status must keep saying so |
| X42 | How does the scraper support sites that only admins manage (SRD decision O5)? | Roles inside the scraper, owner ids only | Owner ids only. Job Engine uses one id for its admins and one for each profile. A watch of any status lets its owner act on the site | The scraper stays free of roles and personal data, and its data and interface do not change |
