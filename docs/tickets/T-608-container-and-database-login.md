# T-608 · Container, database login and memory limit

| | |
| --- | --- |
| Milestone | 6 · Repair, status and deployment |
| Stage | R1 |
| Depends on | T-607 |
| Requirements | SEC-5, SEC-7, REL-4 |
| Design | SDD 19 |
| Size | Medium |
| Network | No. The optional local `docker build` downloads a base image. Skip it when that is not wanted |

## Goal

Prepare the files that let the scraper run as one more container next to Job Engine: its own image, its own database login, a memory limit, and no open port.

**Hard limit for this ticket:** write files only. Do not deploy anything. Do not create, change or log in to any cloud account, project, server or registry. Where the scraper will be hosted is the owner's decision, and it is not made yet.

## Files

- Create: `Dockerfile`, `.dockerignore`, `db/bootstrap.sql`, `deploy/compose.scraper.yml`, `deploy/README.md`, `experiments/memory_check.py`, `tests/test_deploy_files.py`, `docs/evidence/R1-memory.md`

## Build

### `Dockerfile`

- Base image `python:3.12-slim`.
- Install `uv`, copy `pyproject.toml` and `uv.lock`, and install the locked dependencies **without** the development group.
- Copy `src/`, `db/` and `recipes/`. Nothing else.
- Run as a user that is not root.
- Start with `uvicorn src.api:app --host 0.0.0.0 --port 8100`. Inside a container the service must listen on all addresses. It stays private because the Compose file publishes no port.
- No `ENV` line holds a secret. No `.env` file is copied.

### `.dockerignore`

At least: `.env`, `.env.*`, `.git`, `.venv`, `data/`, `experiments/`, `tests/`, `docs/`, `__pycache__`.

### `db/bootstrap.sql`

Three statements that an operator runs once, as the database administrator:

```sql
CREATE ROLE job_scraper LOGIN PASSWORD 'CHANGE_ME';
CREATE DATABASE job_scraper OWNER job_scraper;
REVOKE CONNECT ON DATABASE job_scraper FROM PUBLIC;
```

Add a comment block above them: the password is a placeholder; the role gets no right on any other database; Job Engine's own database must also have `REVOKE CONNECT ... FROM PUBLIC`, which is Job Engine's task.

### `deploy/compose.scraper.yml`

A Compose fragment with one service, `job-scraper`:

- `build: ..`
- `mem_limit: 512m`
- `restart: unless-stopped`
- `environment`: every setting as `${NAME}` taken from the host. No value is written in the file.
- **No `ports:` key.** Other containers reach it by its service name on the shared network.
- `networks`: one external network. Its name is a placeholder with a comment, because Job Engine's Compose project defines it.
- A `healthcheck` that calls `http://127.0.0.1:8100/health` with Python's standard library.

### `deploy/README.md`

Ten to twenty plain lines: what each file is for, the order of steps (bootstrap SQL, set the environment, start the container, call `/v1/health/full`), how to change the service token without downtime (two tokens, then one), and the sentence that hosting is not decided and nothing here needs a cloud service.

### `experiments/memory_check.py`

Builds a fixture site of 2,000 invented jobs in memory, runs one collection over it with a recorded fetcher, and prints the highest memory use of the process, read with `resource.getrusage`. It exits with 1 when the value is above 400 MB. It uses a throwaway test database.

## Tests

`tests/test_deploy_files.py` reads the files as text or YAML:

- The Compose service has no `ports` key, has `mem_limit: 512m`, and every environment value is of the form `${...}`.
- The Dockerfile does not contain `COPY .env`, `COPY . .`, `--dev` or a line starting with `ENV` that names `TOKEN`, `KEY` or `PASSWORD`.
- The Dockerfile sets a `USER` that is not `root`.
- `.dockerignore` lists `.env`.
- `db/bootstrap.sql` contains `CHANGE_ME` and no other password, and does not mention any database other than `job_scraper`.
- No file in `deploy/` names a cloud provider or a host name.
- `memory_check` with 200 jobs runs and reports a number.

## Done when

- [ ] `uv run pytest tests/test_deploy_files.py` passes
- [ ] `uv run python -m experiments.memory_check` reports a value under 400 MB, and the value is written into `docs/evidence/R1-memory.md`
- [ ] If Docker is installed locally: `docker build -t job-scraper:local .` works. If it is not, say so in the hand-off. Do not install it
- [ ] Nothing was deployed, pushed to a registry, or created in any cloud account

## Not in this ticket

- Choosing a host
- Changing Job Engine's Compose files. Its own repository does that
- TLS, proxies and public addresses. The service is private
