# T-417 · Live acceptance of stage S2

| | |
| --- | --- |
| Milestone | 4 · AI set-up |
| Stage | S2 |
| Depends on | T-416, E-07 |
| Requirements | SET-3 to SET-10, SEC-11, SEC-12 |
| Design | SDD 12 |
| Size | Small |
| Network | **Yes.** One real careers site, and paid AI calls |
| Owner needed | Yes. Only the owner runs this ticket |

## Goal

Show once, on a real site and with the real AI, that a URL becomes an approved recipe inside the caps.

The SRD's pass mark speaks of a "hand-built site". Here that means a careers site its company built itself, not one hosted on a standard job platform.

## Before starting

The owner:

1. Picks one site from the census (E-02) that the AI recipe test (E-06) did **not** use.
2. Has read that site's terms of use and accepts reading its public job pages.
3. Sets `GEMINI_API_KEY`, the price settings and `SCRAPER_CONTACT` in `.env`.
4. Agrees to spend at most `AI_CAP_ATTEMPT_USD` (0.50 USD) on this ticket.

An agent must not run this ticket on its own, must not create or change any key, and must not touch any cloud account.

## Files

- Create: `docs/evidence/S2-live-acceptance.md`
- Change: `PROJECT_SPEC.md` (milestone 4 state and evidence)
- Never commit: anything under `data/recorded/`

## Build

Nothing is built. The owner runs these steps and writes down the numbers.

1. `add-site`, `add-watch` with criteria that contain a marker word, for example the role keyword `zzmarker`.
2. `assess --site ID`. Note the result.
3. If plain analysis already produced a recipe, note that and pick another site. The pass mark is about the AI path.
4. `setup --site ID --owner OWNER --max-cost 0.50`.
5. `show-sample`, and compare ten sampled jobs with the live site by eye.
6. `approve`, then `collect`, then `collect` again, then `pull`.
7. Read the attempt's report and the `ai_calls` rows.

Write `docs/evidence/S2-live-acceptance.md` with numbers only: the date, calls, fetches, tokens, cost, how the loop stopped, the checks that passed, `seen_count`, `site_count`, new jobs in run one and in run two, and the coverage counts. No page text, no prompt text, no key.

## Tests

Checked by hand against the list below.

## Done when

- [ ] A recipe with origin `ai` was proposed, passed its checks, and was approved by the owner
- [ ] The attempt spent no more than its `max_cost_usd`, with at most 8 calls and 15 fetches
- [ ] The two collection runs made no AI call: the number of `ai_calls` rows did not change
- [ ] Run two found 0 new jobs
- [ ] The marker word and the owner id appear in no prompt. Check this with the test of T-411 and by reading the code path, not by logging prompts
- [ ] The evidence file is committed and holds numbers only
- [ ] `PROJECT_SPEC.md` shows milestone 4 as done, with this evidence

If the attempt stops at a cap without a recipe, record it honestly, do not raise the cap, and follow the retry rule of E-06.

## Not in this ticket

- More than one site
- Any change in `src/`
