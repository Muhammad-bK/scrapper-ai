# Job Scraper

The Job Scraper watches company careers pages so that nobody has to check them by hand. It is a companion service for Job Engine: Job Engine asks it for new jobs, and stays the judge of every job.

> **Status, 25 December 2026:** the code for release 1 is built, and the checks for stages S1, S2 and R1 pass offline on invented pages with a fake AI. Nothing has read a real careers site or made a paid AI call yet. Those steps wait for the owner: the reference site ([T-306](docs/tickets/T-306-reference-site-recipe.md)), the experiments (E-02, E-03, E-05 to E-07), the live AI set-up (T-417) and the pilot (T-702). Progress is tracked in [PROJECT_SPEC.md](PROJECT_SPEC.md).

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
| [docs/RUNBOOK.md](docs/RUNBOOK.md) | How the operator keeps the service running |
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

Create the scraper's own database. It must not be Job Engine's database. Use one of these two ways.

```bash
createdb job_scraper              # on your own PostgreSQL
docker compose up -d postgres     # or: an optional PostgreSQL on port 5434, which creates the database itself
```

Then set these in `.env`. With the Docker database, take the two database addresses from the top of [docker-compose.yml](docker-compose.yml).

| Setting | What to put there |
| --- | --- |
| `DATABASE_URL` | The scraper's own database, for example `postgresql:///job_scraper` |
| `TEST_DATABASE_URL` | A server where tests may create and drop throwaway databases, for example `postgresql:///postgres` |
| `SCRAPER_SERVICE_TOKENS` | A long random token. Job Engine sends it with every call. Make one with `python3 -c 'import secrets; print(secrets.token_hex(32))'` |
| `SCRAPER_CONTACT` | A contact address or URL. It is shown to websites in the user agent, and is required before any real site is read. Leave it empty until then |

Apply the migrations:

```bash
uv run python -m src.migrate      # prints each file it applies, later: Database is up to date.
```

## Run stage S1

Everything in stage S1 works from the terminal, with no AI. The numbers `1` below are right on an empty database.

[recipes/example.yaml](recipes/example.yaml) reads an **invented** site, so steps 1, 2 and 5 work as written, but steps 3 and 4 cannot read it. For those, use your own recipe for a real site that you are allowed to read, with that site's URL in step 1, and set `SCRAPER_CONTACT`. To see every step work without any website, run `verify_s1.py` (step 7).

```bash
# 1. Add a site and a watch
uv run python -m src.cli add-site --url https://careers.example.org/jobs --name "Example"
#    site 1
uv run python -m src.cli add-watch --site 1 --owner demo
#    watch 1

# 2. Load a hand-written recipe
uv run python -m src.cli load-recipe --site 1 --file recipes/example.yaml
#    recipe version 1 (proposed)

# 3. Real site only: try the recipe, look at the sample, approve it
uv run python -m src.cli sample --site 1 --version 1
#    counts such as "jobs_on_first_page: 3", any "problem:" lines, then the sampled titles
uv run python -m src.cli approve --site 1 --version 1 --owner demo
#    recipe version 1 is active

# 4. Real site only: collect
uv run python -m src.cli collect --site 1
#    run 2: results, reason=none, seen=5 site_count=5 new=5 changed=0 closed=0 incomplete=1 pages=3 requests=8 bytes=4912

# 5. Pull the watch's jobs
uv run python -m src.cli pull --watch 1 --owner demo
#    JSON with "cursor", "has_more", "vacancies", "coverage" and "last_run"; before a collection the list is empty
```

The numbers shown for steps 3 and 4 come from the invented pages in `data/fixtures/simple_html`. Yours will differ. With `SCRAPER_CONTACT` empty, `sample` and `collect` stop with `error: SCRAPER_CONTACT is not set` and read nothing.

**6. Start the service** for Job Engine. While it runs, it also collects every approved site on its schedule. Set `SCRAPER_RUN_WORKER=false` in `.env` to stop that.

```bash
uv run uvicorn src.api:app --host 127.0.0.1 --port 8100
#    Uvicorn running on http://127.0.0.1:8100
```

In a second terminal, in the same folder:

```bash
curl http://127.0.0.1:8100/health
#    {"status":"ok","version":"0.1.0"}
curl -H "Authorization: Bearer $(grep '^SCRAPER_SERVICE_TOKENS=' .env | cut -d= -f2)" http://127.0.0.1:8100/v1/ping
#    {"pong":true}
```

The service listens on the local address only. It is never opened to the internet.

**7. Check stage S1.** This needs `TEST_DATABASE_URL`, but no website and no AI. It makes a throwaway database and drops it.

```bash
uv run python verify_s1.py
#    16 PASS lines, then: 16 of 16 checks passed (database job_scraper_test_... created and dropped)
```

## When the scraper is off

Job Engine must treat a failed call as "no news": it keeps its cursor and tries again later. The scraper keeps no state about what Job Engine received, and a pull changes nothing, so a pull from the same cursor later delivers what was missed. Nothing is lost.

## Troubleshooting

| Problem | What you see | What to do |
| --- | --- | --- |
| Database missing | A traceback ending in `psycopg.OperationalError: ... database "job_scraper" does not exist` | Create the database, or correct `DATABASE_URL` in `.env` |
| Token missing | `/health` answers, but `/v1/...` answers 401, `The token is missing or wrong.` | Set `SCRAPER_SERVICE_TOKENS`, restart the service, and send the same token |
| `SCRAPER_CONTACT` missing | `error: SCRAPER_CONTACT is not set` | Set it to a real contact address or URL |
| robots.txt disallows | `problem: The list page could not be read: robots_disallowed (robots.txt does not allow this path).` | The site does not allow this page. Do not work around it: leave the site out |
| Unknown key in the recipe | `error: script: Extra inputs are not permitted` (the key's name comes first) | Remove or rename that key. See [recipes/README.md](recipes/README.md) |

## Checks

```bash
uv run ruff check src tests     # style and simple mistakes
uv run pytest                   # unit tests, offline, on throwaway databases
uv run python verify_s1.py      # stage S1, end to end, offline
uv run python verify_s2.py      # stage S2: AI set-up with a fake AI, offline
uv run python verify_r1.py      # the pilot feature set, offline
```

Each script makes and drops its own throwaway database. The `checks` workflow on GitHub runs all of them.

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
