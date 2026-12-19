# T-306 · Hand-written recipe for the reference site

| | |
| --- | --- |
| Milestone | 3 · Stage S1 complete |
| Stage | S1 |
| Depends on | T-304 |
| Requirements | SET-1, SET-2, COL-5, POL-1, POL-3 |
| Design | SDD 5, 12.9 |
| Size | Medium |
| Network | **Yes.** Public pages of one careers site. The owner must say yes first |
| Owner needed | Yes, to start it and to approve the sample |

## Goal

Read one real careers site end to end with a recipe a person wrote, and show that the collected count equals the site's own count.

## Before starting

The SRD names the Fraunhofer careers site as the reference site for stage S1. Do not start until the owner has:

1. Confirmed the site, and its exact careers URL.
2. Read the site's terms of use and said that reading its public job pages is acceptable.
3. Set `SCRAPER_CONTACT` in `.env` to a real contact address or URL.

If any of the three is missing, stop and ask. Do not pick another site on your own.

## Files

- Create: `recipes/<site>.yaml`, `data/fixtures/reference_like/` (hand-made), `tests/test_reference_like.py`, `docs/evidence/S1-reference-site.md`
- Never commit: anything under `data/recorded/`

## Build

1. `add-site` and `add-watch` (empty criteria) with the operator commands.
2. Save the first list page and one job page with `save-page` into `data/recorded/<site>/`. This folder is git-ignored. Read the two files to learn the layout.
3. Make at most 20 requests to the site in this whole ticket, outside of the sample and the collection runs.
4. Write `recipes/<site>.yaml` by hand. It must have:
   - at least one anchor on the list page,
   - an `empty_marker`, if the site shows a clear "no jobs" text,
   - a `count`, if the site shows a total,
   - a `posting_id` field, if the site has one,
   - the `detail` part with `structured_data: prefer` when job pages carry `JobPosting` data.
5. `load-recipe`, then `sample`. Fix the recipe until the sample has no problems.
6. Show the sample to the owner. Only the owner runs `approve`.
7. Run `collect`. Then run it a second time.
8. Run `pull` for the watch.
9. Build `data/fixtures/reference_like/`: a small invented site with the **same kind of layout** and **invented jobs**. Write every job text yourself. Copy no sentence, name or job from the real site. Add a recipe for it and a test like the ones in T-109.
10. Write `docs/evidence/S1-reference-site.md` with numbers only: the date, the run ids, outcome, reason, `seen_count`, `site_count`, completeness, new jobs in run one and in run two, pages, requests, and the coverage counts of the pull. No page text.

## Tests

- `tests/test_reference_like.py`: the look-alike recipe returns its invented jobs, with a count that matches.
- The live steps are checked by hand against the list below.

## Done when

- [ ] The owner approved the sample
- [ ] Run one: outcome `results`, `seen_count == site_count`, completeness `verified`
- [ ] Run two: `new_count == 0`
- [ ] The pull returns vacancies, and `matched + held_back == collected`
- [ ] `git status` shows nothing from `data/recorded/`
- [ ] The evidence file is committed and holds no page text
- [ ] `uv run pytest` passes

If the site shows no total count, record that in the evidence file and tell the owner. The stage pass mark needs a count, so the owner then chooses another reference site.

## Not in this ticket

- More than one real site
- Any AI call
- Any change in `src/`. If the engine cannot read the site, stop and report what is missing. Do not add an engine feature here
