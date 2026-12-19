# E-03 · Freshness benchmark

| | |
| --- | --- |
| Milestone | E · Experiment |
| Stage | S0 |
| Depends on | T-115, T-202, T-304, E-02 |
| Requirements | COL-6, COL-7, VAC-7 (it supplies their real numbers) |
| Design | SDD 11.3, 13.2 |
| Size | Medium |
| Network | **Yes.** List pages of 5 to 10 sites, four times a day, for 7 days |
| Owner needed | Yes: sites, recipes, and a short check each day |

## Goal

Measure for seven days how fast jobs appear and vanish on real sites, and whether replaying recipes with no AI keeps finding the right jobs. The results set the collection interval and the closing rule.

## Before starting

The owner picks 5 to 10 census sites and has a working recipe for each: hand-written (the method of T-306) or from plain analysis. The recipe files stay in `experiments/input/recipes/`, which is git-ignored.

## Files

- Create: `experiments/snapshot.py`, `experiments/freshness_report.py`, `experiments/audit_template.csv`, `tests/test_freshness.py`
- Written by the runs, never committed: `experiments/output/snapshots.jsonl`, `experiments/output/audit.csv`
- Committed at the end: `docs/evidence/S0-freshness.md`

## Build

### `experiments/snapshot.py`

`uv run python -m experiments.snapshot --recipes experiments/input/recipes --out experiments/output/snapshots.jsonl`

The script needs `DATABASE_URL` to point at a database whose name ends in `_exp`, and refuses any other name (the same rule as E-02). The live fetcher counts requests per site, so each recipe needs a site row: for each recipe file, find the site with `find_site_by_url(recipe.start_urls[0])`, or create it with `create_site(recipe.start_urls[0], <file name>, sorted(recipe_hosts(recipe)))`. Build `LiveFetcher(site_id, site["allowed_hosts"], RunBudget(recipe.limits))`.

Then, for each recipe file: run `list_pass` only, with that fetcher, and add one line to the output: the time, a site label (the file name), the outcome fields (`anchors_ok`, `stopped_by`, `site_count`), and the list of vacancy keys from `assign_keys`. No titles, no page content.

The owner runs it four times a day for seven days, by hand or with the laptop's own scheduler. It makes no AI call.

### `experiments/freshness_report.py`

Pure functions over the snapshot lines:

```python
def lifetimes(snapshots: list[dict]) -> dict[str, list[float]]: ...     # hours a key stayed visible, per site
def flicker(snapshots: list[dict]) -> dict[str, int]: ...               # keys that vanished and came back
def missed_at_interval(snapshots: list[dict], hours: int) -> dict[str, int]: ...
def count_agreement(snapshots: list[dict]) -> dict[str, float]: ...     # share of snapshots where seen == site_count
```

- `flicker` counts keys that were missing in exactly one snapshot and present before and after. This number tests the rule "close after two complete runs".
- `missed_at_interval` counts jobs that appeared and vanished between two snapshots that are `hours` apart. Report it for 6, 12 and 24 hours.

### Daily check

Once a day the owner fills one line per site in `audit.csv`, from the template: jobs on the live page, jobs collected, jobs missing, fields checked on 10 jobs, fields that were right.

### Report

`docs/evidence/S0-freshness.md`, numbers only, sites labelled by letter:

- new and vanished jobs per day, per site,
- median and shortest lifetime,
- flicker counts,
- jobs missed at 6, 12 and 24 hours,
- recall and field accuracy from the daily checks,
- one line of advice each for: the default interval, the closing rule, and the weekly re-read.

## Tests

No network.

- `lifetimes`, `flicker`, `missed_at_interval` and `count_agreement` on a hand-made series of eight snapshots give the expected numbers.
- A key missing in one snapshot only is counted as flicker. A key missing in two is not.
- `snapshot` with a fixture fetcher writes one line with keys and no titles.

## Done when

- [ ] `uv run pytest tests/test_freshness.py` passes
- [ ] Seven days of snapshots exist, with at least 3 a day for at least 5 sites
- [ ] Recall is at least 95% and field accuracy at least 98% in the daily checks, or the misses are explained
- [ ] The report is committed with numbers only

## Not in this ticket

- Changing any default. The report advises, and E-07 decides
- Detail pages. Only the list is read
