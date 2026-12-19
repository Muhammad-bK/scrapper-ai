# Job Scraper · Tech stack

The scraper uses the same stack as Job Engine wherever both projects do the same kind of work. It adds two small libraries and two developer tools, and it leaves out everything Job Engine needs only for its web app and CVs.

The rule behind every row: **same tool as Job Engine unless a requirement forces a difference**. Each difference names the requirement that forces it.

## The stack

| Area | Job Engine uses | The scraper uses | Same? |
| --- | --- | --- | --- |
| Language and packages | Python 3.12, `uv` | Python 3.12, `uv` | Same |
| Web service | FastAPI and Uvicorn, synchronous code | FastAPI and Uvicorn, synchronous code | Same |
| Database | PostgreSQL 17 | PostgreSQL 17, same server, its own database and login | Same server, separate database (SEC-5) |
| Database access | `psycopg` with hand-written SQL, no ORM | `psycopg` with hand-written SQL, no ORM | Same |
| Schema changes | Numbered SQL files in `db/migrations/`, applied by `src/migrate.py` | The same pattern | Same |
| Data shapes | Pydantic v2 models | Pydantic v2 models, including the recipe format | Same |
| Outgoing web requests | `httpx` | `httpx`, wrapped by one safe fetcher | Same library, stricter wrapper (SEC-2 to SEC-4) |
| Page text | `trafilatura` | `trafilatura` for whole-page text | Same |
| Reading parts of a page | Not needed | `lxml` with `cssselect` | `lxml` already comes with `trafilatura`. `cssselect` is new |
| Pattern matching | Python `re` | `regex`, because it can stop a slow pattern | New (SEC-4, SEC-6) |
| Settings | `.env` read by `python-dotenv` | The same | Same |
| Recipe files | YAML for seed files (`pyyaml`) | YAML for hand-written recipes (`pyyaml`) | Same |
| AI calls | `google-genai`, one gateway function in `src/llm.py` | The same SDK and the same gateway shape, plus a spending check before each call | Same, with a budget (SEC-12) |
| Background work | A local process runner, with a PostgreSQL task table planned | A PostgreSQL task table with leases, and one worker inside the service | Same direction, no broker |
| Checks | `verify_*.py` scripts with fixtures | `verify_*.py` scripts with fixtures, plus `pytest` for small unit tests | `pytest` is new, for development only |
| Code linting | None | `ruff`, for development only | New, for development only |
| Containers | Docker Compose | One more service in the same Compose project | Same |
| Web app | Next.js, React, TypeScript | None. The scraper's pages live inside Job Engine | Left out (D7.23) |
| CV tools | Jinja2, LaTeX, `pypdf` | None | Left out |

## What is new, and why

Job Engine's rules ask for a reason before any new dependency. These are the reasons.

| Addition | What it does | Why it is needed | Cost |
| --- | --- | --- | --- |
| `cssselect` | Lets `lxml` find page parts by CSS selector | Recipes name page parts with CSS selectors (D7.17). `lxml` cannot read CSS selectors without it | Small, pure Python, maintained by the Scrapy project |
| `regex` | Runs a pattern with a time limit | A recipe can hold a pattern written by the AI. A badly built pattern can hang Python's own `re` forever. `regex` stops after 100 ms | One compiled package, widely used |
| `pytest` (development only) | Runs small tests | Every ticket needs a quick check that a small model can run and read. One large script per stage is too coarse for that | Not installed in the service image |
| `ruff` (development only) | Finds unused imports, undefined names and style slips | It catches the common slips of a small model before a person reviews the change | Not installed in the service image |

No other dependency is allowed without the owner's approval. [AGENTS.md](../AGENTS.md) holds that rule.

## What is deliberately not used

| Not used | Reason |
| --- | --- |
| A browser (Playwright, Selenium, Puppeteer) | Release 1 reads plain web requests only (O2). A site that needs a browser is reported as unsupported |
| An ORM or query builder | Job Engine uses hand-written SQL. Two styles would split the code |
| An agent framework (LangChain and similar) | The AI has two allowed actions, and plain Python checks each one (SEC-10) |
| A crawler framework (Scrapy, Crawl4AI and similar) | The safety rules must hold on every request, so the engine stays small and owned (D7.20) |
| A message broker or queue service (Redis, Celery, RabbitMQ) | A PostgreSQL task table is enough at this scale (D7.21) |
| A JSON-path library | Recipes need five path forms. A 40-line function covers them |
| `async` code | Job Engine is synchronous. Two collections at a time need threads, not an event loop |
| Any cloud service | Nothing here creates, changes or needs a cloud resource. The service runs on a laptop first, then on the shared host |

## Versions

Shared libraries start at the versions Job Engine has locked today. `uv.lock` in this repository then pins the exact versions.

| Package | Minimum version |
| --- | --- |
| `fastapi` | 0.165.0 |
| `uvicorn` | 0.55.0 |
| `psycopg[binary]` | 3.3.9 |
| `pydantic` | 2.14.4 |
| `httpx` | 0.29.0 |
| `trafilatura` | 2.4.0 (brings `lxml` 6.x) |
| `google-genai` | 3.6.1 |
| `python-dotenv` | 1.2.4 |
| `pyyaml` | 6.0.4 |
| `cssselect`, `regex`, `pytest`, `ruff` | The latest stable release when ticket T-001 runs |

The default AI model is `gemini-3.5-flash-lite`, the same default as Job Engine. The model name and its prices are settings, not code.

## One mechanism checked before the design

The fetch safety rule says the scraper must connect only to an address it has checked. This was tried with `httpx` 0.29.0 on 19 December 2026 and it works:

1. Look up the host name and check every address it returns.
2. Send the request to the checked address, with the host name in the `Host` header.
3. Pass `extensions={"sni_hostname": host}` so that the secure connection is checked against the host name.
4. Use a new client for each request. A reused connection skips these checks.

A request with the wrong name was refused. The design in [SDD.md](SDD.md) builds on this.
