# T-304 · Operator commands

| | |
| --- | --- |
| Milestone | 3 · Stage S1 complete |
| Stage | S1 |
| Depends on | T-207, T-208, T-211, T-212, T-102 |
| Requirements | SET-1, COL-1 |
| Design | SDD 2, 10.1 |
| Size | Medium |
| Network | No (the tests use fixtures) |

## Goal

Give the owner plain commands to run the whole pipeline from a terminal, with no service running.

## Files

- Create: `src/cli.py`, `tests/test_cli.py`

## Build

`uv run python -m src.cli <command> [options]`. Use `argparse` with sub-commands. Each command is one small function that takes the parsed arguments and returns an exit code. `main(argv: list[str] | None = None) -> int` is the entry point.

| Command | Options | Does | Prints |
| --- | --- | --- | --- |
| `add-site` | `--url`, `--name`, `--host` (may repeat) | `create_site(normalize_site_url(url), name, hosts)`. The URL's own host is always in the list | `site <id>` |
| `add-watch` | `--site`, `--owner`, `--criteria FILE` (optional JSON file) | `create_watch(...)`. No file means empty criteria | `watch <id>` |
| `load-recipe` | `--site`, `--file` | `load_recipe_file`, then `save_recipe(..., RecipeOrigin.HAND)` | `recipe version <n> (proposed)` |
| `sample` | `--site`, `--version` | `sample_recipe(site, version)` right now, in this process | The sample summary and the sampled titles, one per line |
| `show-sample` | `--site`, `--version` | Reads the stored sample | The stored sample as indented JSON |
| `approve` | `--site`, `--version`, `--owner` | `decide_recipe(..., True, owner)` | `recipe version <n> is active` |
| `reject` | `--site`, `--version`, `--owner` | `decide_recipe(..., False, owner)` | `recipe version <n> is rejected` |
| `collect` | `--site` | `collect_site(site)` right now, in this process | One line with the run id, outcome, reason and counts |
| `pull` | `--watch`, `--owner`, `--cursor` (default 0), `--limit` (default 200) | `pull(...)` | The answer as indented JSON |
| `save-page` | `--site`, `--url`, `--out` | Fetches one page with `LiveFetcher` and writes the body to `--out` | The status, content type and size |
| `run-worker` | none | `src.worker.main()` | — |

Rules:

- `main` calls `migrate()` first, so a fresh database works.
- A `ValueError` from a helper is printed as `error: <message>` on standard error, and the exit code is 1. No traceback for expected errors.
- An unknown site, watch or version prints `error: not found` and returns 1.
- `save-page` refuses any `--out` path that is not inside `data/recorded/`. That folder is git-ignored. Real pages must never be written anywhere else.
- `sample`, `collect` and `save-page` use the live fetcher. They need `SCRAPER_CONTACT` to be set, and they obey every rule of the fetcher.
- Printed output never contains a token or a key.

## Tests

With the `db` fixture. Call `main([...])` and read the output with `capsys`. Patch `src.sample.LiveFetcher` and `src.collect.LiveFetcher` with a function `(site_id, allowed_hosts, budget)` that returns `fixture_fetcher("simple_html", budget)`.

- `add-site` prints `site 1`, and the row has the URL's host in `allowed_hosts`.
- `add-site` with `--host api.example.test` stores both hosts.
- `add-watch` with a criteria file stores those criteria. A file with an unknown key returns 1.
- `load-recipe` with the fixture recipe file prints `recipe version 1 (proposed)`.
- `sample` prints 3 titles.
- `show-sample` prints JSON that parses and has a `summary`.
- `approve` then `collect` prints a line containing `results` and `seen=5`.
- `pull` prints JSON with 4 vacancies.
- `reject` on a fresh proposed version prints `is rejected`.
- `collect --site 99` returns 1 and prints `error: not found`.
- `save-page --out /tmp/x.html` returns 1 and makes no request.
- Running with no command prints the help and returns 2.

## Done when

- [x] `uv run pytest tests/test_cli.py` passes
- [x] `uv run ruff check src tests` reports no problems
- [x] `uv run python -m src.cli --help` lists every command with a one-line description

## Not in this ticket

- Calling the HTTP API from the commands. They call the Python functions directly
- Commands for AI set-up (T-412), switches (T-508) and replay (T-609)
