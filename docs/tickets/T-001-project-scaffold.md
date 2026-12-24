# T-001 · Project scaffold

| | |
| --- | --- |
| Milestone | 0 · Foundation |
| Stage | S1 |
| Depends on | Nothing |
| Requirements | None directly. Every later ticket needs it |
| Design | SDD 3, TECH_STACK |
| Size | Small |
| Network | Only to install packages |

## Goal

Create the empty project so that `uv sync`, `uv run pytest` and `uv run ruff check` all work.

## Files

- Create: `pyproject.toml`, `.python-version`, `.env.example`, `docker-compose.yml`, `src/__init__.py`, `tests/test_scaffold.py`
- Change: `.gitignore` (add lines only)
- Leave alone: everything under `docs/`, and `AGENTS.md`, `CLAUDE.md`, `PROJECT_SPEC.md`, `README.md`

## Build

1. `.python-version` holds the single line `3.12`.
2. `pyproject.toml`:
   - `[project]`: `name = "job-scraper"`, `version = "0.1.0"`, `requires-python = ">=3.12"`.
   - `dependencies`: `fastapi>=0.165.0`, `uvicorn>=0.55.0`, `psycopg[binary]>=3.3.9`, `pydantic>=2.14.4`, `httpx>=0.29.0`, `trafilatura>=2.4.0`, `google-genai>=3.6.1`, `python-dotenv>=1.2.4`, `pyyaml>=6.0.4`, `cssselect`, `regex`.
   - `[dependency-groups]` → `dev = ["pytest", "ruff"]`.
   - `[tool.pytest.ini_options]`: `pythonpath = ["."]`, `testpaths = ["tests"]`, `addopts = "-m 'not live and not paid'"`, and markers `live: needs the public internet` and `paid: costs money, owner only`.
   - `[tool.ruff]`: `line-length = 110`, `target-version = "py312"`. `[tool.ruff.lint]`: `select = ["E", "F", "I", "B", "UP"]`.
3. Run `uv sync`. Commit the `uv.lock` it writes.
4. `src/__init__.py` is empty.
5. `tests/test_scaffold.py` has one test that imports `src` and asserts `True`.
6. `.env.example` lists every setting from SDD section 16, in that order, each with its default. Secrets stay empty: `SCRAPER_SERVICE_TOKENS=`, `SCRAPER_CONTACT=`, `GEMINI_API_KEY=`, and the four price settings. Add a one-line comment above each group.
7. `docker-compose.yml` offers an optional local PostgreSQL 17: service `postgres`, user `jobscraper`, password `jobscraper`, database `job_scraper`, port `127.0.0.1:5434:5432`, volume `scraper_pgdata`. A comment at the top says it is optional and shows the matching `DATABASE_URL` and `TEST_DATABASE_URL`.
8. `.gitignore` must contain: `.env`, `.venv/`, `__pycache__/`, `*.py[cod]`, `.pytest_cache/`, `.ruff_cache/`, `data/recorded/`, `experiments/**/input/`, `experiments/**/output/`.

## Tests

- `tests/test_scaffold.py` passes.

## Done when

- [x] `uv sync` finishes with no error
- [x] `uv run pytest` reports 1 passed
- [x] `uv run ruff check src tests` reports no problems
- [x] `uv.lock` is committed and `.env` is not

## Not in this ticket

- Any module besides the empty `src/__init__.py`
- A Dockerfile for the service (T-608)
- CI (T-008)
