# E-06 · AI recipe test

| | |
| --- | --- |
| Milestone | E · Experiment |
| Stage | S0 |
| Depends on | T-412, T-413, E-02 |
| Requirements | SET-4, SET-5, SET-6, SET-7, SET-9, SET-10 |
| Design | SDD 12.4 |
| Size | Medium |
| Network | **Yes.** Eight real careers sites, and paid AI calls |
| Owner needed | Yes. Only the owner runs the paid part |

## Goal

Find out whether the AI can write a working recipe for hard sites at a known price. This is the experiment that decides how the AI part goes ahead.

**Pass mark (SRD):** on at least 8 hand-built sites, the AI writes a valid recipe for 6, each for at most 1 USD.

"Hand-built" means a careers site its company built itself, not one hosted on a standard job platform. These are the hard cases.

## Before starting

The owner:

1. Picks the eight sites A to H from the census (E-02). Each must be supported, custom-built, and **not** solved by plain analysis.
2. Has read each site's terms of use.
3. Sets the key, the prices and `SCRAPER_CONTACT`.
4. Sets, for this experiment only, in the experiment's own `.env`: `AI_CAP_ATTEMPT_USD=1.00`, `AI_CAP_SITE_MONTH_USD=3.00`, `AI_CAP_TOTAL_MONTH_USD=25.00`.
5. Uses a database whose name ends in `_exp`.

An agent must not run the paid part, must not create or change a key, and must not touch any cloud account.

## Files

- Create: `experiments/ai_recipe_test.py`, `experiments/ai_audit_template.csv`, `tests/test_ai_recipe_test.py`
- Written by the runs, never committed: `experiments/output/ai_test_round<n>.json`
- Committed at the end: `docs/evidence/S0-ai-recipe-test.md`

## Build

`uv run python -m experiments.ai_recipe_test --sites experiments/input/ai_sites.txt --round 1 --confirm-paid-calls` (the script refuses to start without the last flag, so no paid call is made by accident)

For each site, in order:

1. Register it, run the assessment, and confirm that plain analysis found nothing.
2. `start_setup` with `max_cost_usd = 1.00`, then `run_setup`.
3. Record: the attempt's state, how the loop stopped, calls, fetches, tokens, cost, the checks that failed last, and the recipe version if one was proposed.
4. Stop the whole run when the total spent in this round passes 8 USD.

`score(results: list[dict]) -> dict` is a pure function: sites tried, recipes proposed, cost per site, total cost, the highest cost of one site.

**A recipe is "valid" when two things are true:** it passed the checks, and the owner compared its sample of 10 jobs with the live site and found the titles, links and descriptions right. The owner records that in the audit file.

### If the mark is missed

Follow the SRD exactly:

1. Change **one** thing: the page view, the prompt text, the loop size or the model. Make that change through a normal ticket, with tests.
2. Run the test again on the same eight sites, as the next round.
3. Stop after three rounds or 25 USD in total, and bring the results to the owner.

The AI part stays in the product either way. Hand-written recipes cover the pilot sites in the meantime.

### Report

`docs/evidence/S0-ai-recipe-test.md`, numbers only, sites by letter. Per round: what was changed, valid recipes out of eight, cost per site, total cost, calls and fetches per site, how each loop stopped, and the most common failed checks. No page text, no prompt text, no host name.

## Tests

No network and no real AI. Use `FakeAi` and fixtures.

- `score` on a hand-made result list gives the right numbers.
- A run over two fixture sites with a fake AI writes a result file with one entry per site.
- The run stops when the round's spending limit is passed. Use high fake prices.
- A database name that does not end in `_exp` stops the script before any request.

## Done when

- [x] `uv run pytest tests/test_ai_recipe_test.py` passes
- [ ] The owner ran at least one round
- [ ] The report is committed with numbers only, and states plainly whether the mark was met
- [ ] Total spending stayed at or under 25 USD

## Not in this ticket

- Changing the caps in `.env.example` or in the code. The experiment values live only in the owner's own `.env`
- Tuning without a round. Every change is measured
