# Job Scraper

The Job Scraper watches company careers pages so that nobody has to check them by hand. It is a companion service for Job Engine: Job Engine asks it for new jobs, and stays the judge of every job.

> **Status, 19 December 2026:** requirements, design and tickets are complete. No code exists yet. The first piece of work is [T-001](docs/tickets/T-001-project-scaffold.md). The commands in this file describe how the finished service is run. Each one starts working when its ticket is done, and ticket T-308 re-checks this file against the real code.

## How it works

1. **Set-up, once per site.** The scraper works out how to read a careers site and saves the answer as a *recipe*. A recipe is data, never code. Plain analysis is tried first. If that is not enough, an AI may help, but only after the user agreed to a maximum cost. A user looks at sample jobs before the recipe goes live.
2. **Collection, on a schedule.** A shared *engine* follows the recipe: it reads the job list, reads new job pages, and tracks each job as new, changed or closed. No AI is used here.
3. **Delivery, on request.** Job Engine pulls each user's matching jobs. The scraper filters loosely, and always reports how many jobs it held back.

```mermaid
flowchart LR
    JE["Job Engine"] -->|"register, approve, pull"| API["Scraper API"]
    API --> DB[("PostgreSQL")]
    W["Worker"] --> DB
    W --> E["Engine"]
    E --> F["Safe fetcher"]
    F -->|"GET only"| Sites["Careers sites"]
    W -.->|"set-up and repair only"| AI["AI provider"]
```

## Where to read more

| Document | What it tells you |
| --- | --- |
| [PROJECT_SPEC.md](PROJECT_SPEC.md) | Goal, scope, milestones and how far the project is |
| [AGENTS.md](AGENTS.md) | The rules every agent and contributor must follow |
| [docs/SRD.md](docs/SRD.md) | The requirements and the decisions behind them |
| [docs/SDD.md](docs/SDD.md) | The design |
| [docs/TECH_STACK.md](docs/TECH_STACK.md) | The tools, and why each one |
| [docs/tickets/README.md](docs/tickets/README.md) | All tickets, in working order |
| [docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md) | What was assumed during planning |

## Technology

The stack copies Job Engine's on purpose.

| Area | Tool |
| --- | --- |
| Language and packages | Python 3.12, `uv` |
| Web service | FastAPI and Uvicorn, synchronous code |
| Database | PostgreSQL 17, hand-written SQL with `psycopg`, numbered migration files |
| Data shapes | Pydantic v2 |
| Web requests | `httpx`, behind one safe fetcher |
| Reading pages | `lxml` with `cssselect`, `trafilatura`, `regex` with a time limit |
| AI | `google-genai`, one gateway function, a budget check before every call |
| Background work | A task table in PostgreSQL and worker threads. No broker |
| Checks | `pytest`, `ruff`, and `verify_*.py` scripts per stage |

Not used: a browser, an ORM, agent or crawler frameworks, a message broker, `async`, any cloud service.

## Set-up

You need Python 3.12, [`uv`](https://docs.astral.sh/uv/) and PostgreSQL 17.

```bash
git clone https://github.com/Muhammad-bK/scrapper-ai.git
cd scrapper-ai
uv sync
cp .env.example .env
```

Create the scraper's own database. It must not be Job Engine's database.

```bash
createdb job_scraper
```

If you have no PostgreSQL, the repository offers an optional one through Docker, on port 5434:

```bash
docker compose up -d postgres
```

Then set these in `.env`:

| Setting | What to put there |
| --- | --- |
| `DATABASE_URL` | The scraper's own database, for example `postgresql:///job_scraper` |
| `TEST_DATABASE_URL` | A server where tests may create and drop throwaway databases, for example `postgresql:///postgres` |
| `SCRAPER_SERVICE_TOKENS` | A long random token. Job Engine sends it with every call |
| `SCRAPER_CONTACT` | A contact address or URL. It is shown to websites in the user agent, and is required before any real site is read |

Apply the migrations:

```bash
uv run python -m src.migrate
```

## Run stage S1

Everything in stage S1 works from the terminal, with no AI.

```bash
# 1. Add a site and a watch
uv run python -m src.cli add-site --url https://careers.example.org/jobs --name "Example"
uv run python -m src.cli add-watch --site 1 --owner demo

# 2. Load a hand-written recipe, try it, look at the sample
uv run python -m src.cli load-recipe --site 1 --file recipes/example.yaml
uv run python -m src.cli sample --site 1 --version 1

# 3. Approve it, collect, and pull
uv run python -m src.cli approve --site 1 --version 1 --owner demo
uv run python -m src.cli collect --site 1
uv run python -m src.cli pull --watch 1 --owner demo
```

Start the service for Job Engine:

```bash
uv run uvicorn src.api:app --host 127.0.0.1 --port 8100
curl http://127.0.0.1:8100/health
```

The service listens on the local address only. It is never opened to the internet.

## Checks

```bash
uv run ruff check src tests     # style and simple mistakes
uv run pytest                   # unit tests, offline, on throwaway databases
uv run python verify_s1.py      # stage S1, end to end, offline
uv run python verify_s2.py      # stage S2, with a fake AI
uv run python verify_r1.py      # the pilot feature set
```

No check needs the internet or an AI key. Tests that do are marked `live` or `paid`, and are skipped unless someone asks for them by name.

## AI account, key and cost

AI is used only for set-up and repair, and only after a user agreed to a maximum cost.

| Setting | Meaning |
| --- | --- |
| `GEMINI_API_KEY` | The provider key. Leave it empty until stage S2 |
| `LLM_MODEL` | The model. The default is the same as Job Engine's |
| `LLM_PRICE_INPUT_USD_PER_MTOK`, `LLM_PRICE_OUTPUT_USD_PER_MTOK` | The model's prices. **You must set them.** Without a price, every AI call is refused |
| `AI_CAP_ATTEMPT_USD` | Most one set-up may spend. Default 0.50 |
| `AI_CAP_SITE_MONTH_USD` | Most one site may spend in a month. Default 2.00 |
| `AI_CAP_TOTAL_MONTH_USD` | Most the whole service may spend in a month. Default 10.00 |

Check the provider's current price page before you set the prices. Collection on a schedule never makes an AI call.

## Data and privacy

- The scraper has its own database and cannot read Job Engine's.
- It knows a user only as an opaque id, plus the search criteria that user chose to share. It stores no names, emails, CVs or ratings.
- Job text is removed 90 days after a job closed. The rest of the row goes after 12 months.
- Logs never hold page content, criteria, tokens or query strings.
- Pages copied from real websites are never committed to this repository.

## Being a polite visitor

The scraper reads public pages only. It obeys robots.txt, waits two seconds between requests to a site, stops at 2,000 requests a day per site, and tells every site honestly what it is. It never logs in, never solves a CAPTCHA, and never works around a block. A blocked site is reported as blocked.

## Contributing

Work is done one ticket at a time. Read [AGENTS.md](AGENTS.md), then pick the next ticket in [docs/tickets/README.md](docs/tickets/README.md).
