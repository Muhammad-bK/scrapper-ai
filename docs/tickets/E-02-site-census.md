# E-02 · Site census

| | |
| --- | --- |
| Milestone | E · Experiment |
| Stage | S0 |
| Depends on | T-405 |
| Requirements | REG-3, REG-4 (and the SRD's open item "working numbers") |
| Design | SDD 12.2 |
| Size | Medium |
| Network | **Yes.** One page per site on the owner's list |
| Owner needed | Yes, to supply the list and to start the run |

## Goal

Look once at the 30 to 50 careers sites the owner cares about, and learn what share the scraper can read, which platforms they use, and which sites are good test sites for the AI.

## Before starting

The owner puts the URLs in `experiments/input/sites.txt`, one per line. This file is git-ignored, because the list shows where a person wants to work. The owner also sets `SCRAPER_CONTACT`.

## Files

- Create: `experiments/__init__.py`, `experiments/census.py`, `experiments/README.md`, `tests/test_census.py`
- Written by the run, never committed: `experiments/output/census.csv`
- Committed after the run: `docs/evidence/S0-census.md`

## Build

`uv run python -m experiments.census --input experiments/input/sites.txt --out experiments/output/census.csv`

1. The script needs `DATABASE_URL` to point at a database whose name ends in `_exp`. It refuses any other name. This keeps experiment rows out of the working database.
2. For each URL: `normalize_site_url`, `create_site` (skip one that already exists), then `assess_site`. One page request per site, through the normal fetcher with all its rules.
3. Write one CSV row per site: `host`, `reachable`, `allowed`, `platform`, `structured_data`, `job_links`, `needs_login`, `needs_browser`, `redirect_host`, `supported`, `reason`.
4. Print a summary: how many sites in total, supported, unsupported by reason, with structured data, per platform, and custom-built (no platform found).
5. `summarise(rows) -> dict` is a pure function that builds those numbers. `--summary-only` reads an existing CSV and prints the summary again.

The script never calls the AI and never writes page content to disk.

### After the run

Write `docs/evidence/S0-census.md` with **numbers only**:

- sites looked at, supported, and unsupported by reason,
- sites with structured job data,
- sites per platform, and custom-built sites,
- how many sites plain analysis could probably solve (structured data present),
- the letters A to H for the eight custom-built sites proposed for the AI recipe test. The key from letter to site stays in `experiments/output/`.

No host name and no company name goes into a committed file.

## Tests

No network. Use fixtures and the `db` fixture.

- `summarise` on six hand-made rows gives the right counts.
- A run over three fixture sites (patch the fetcher) writes three CSV rows with the right columns.
- A database name that does not end in `_exp` makes the script exit with an error before any request. In the test, patch the name check to accept the test database for the positive cases.
- A URL that is already in the database is not assessed twice.

## Done when

- [ ] `uv run pytest tests/test_census.py` passes
- [ ] The owner ran the census, and `docs/evidence/S0-census.md` is committed with numbers only
- [ ] `git status` shows nothing from `experiments/input/` or `experiments/output/`

## Not in this ticket

- Writing recipes for the census sites
- More than one request per site
