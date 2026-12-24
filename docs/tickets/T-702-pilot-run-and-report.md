# T-702 · Pilot run and report

| | |
| --- | --- |
| Milestone | 7 · Pilot |
| Stage | R1 |
| Depends on | T-610, T-701, E-07, T-417 |
| Requirements | Success measures M1 to M7 (release 1 acceptance) |
| Design | SRD "Acceptance" |
| Size | Large (14 days of elapsed time, little work per day) |
| Network | **Yes.** At least 5 real careers sites, on their normal schedule |
| Owner needed | Yes. The owner runs the pilot |

## Goal

Run the scraper for 14 days with at least 5 sites and 2 users, and show whether the seven success measures hold. This is the acceptance of release 1.

## Before starting

All of these must be true. If one is not, the pilot does not start.

| Condition | Who |
| --- | --- |
| `verify_s1.py`, `verify_s2.py` and `verify_r1.py` pass | Any agent |
| Job Engine's side is ready: the new source, the admins' site list page, the status page, and a fallback when the scraper is off | Job Engine's own tickets |
| Job Engine reports its own hosting and recovery checks as done, if real CVs are involved | The owner |
| A place to run both services is chosen | The owner. Not decided in this repository |
| At least 5 sites are chosen, and their terms of use were read | The owner |
| At least 2 users agreed to take part | The owner |
| `SCRAPER_CONTACT`, the token, the key and the prices are set | The owner |

An agent must not choose a host, create an account, or deploy anything for this ticket.

## Files

- Create: `docs/evidence/R1-pilot-report.md`
- Change: `PROJECT_SPEC.md` (milestone 7 and the acceptance table)
- Never commit: the filled audit sheets, site names, user names

## Build

Nothing is built. The steps:

1. Set up each site: plain analysis, AI set-up with the user's permission, or a hand-written recipe. Approve each sample.
2. Each user registers their watch and the criteria they want to share.
3. Let the schedule run for 14 days. Do not start collections by hand, except after a repair.
4. Every day, about 5 minutes: follow "Daily look" in the runbook, and fill the audit line for two sites (rotate, so each site is audited at least four times).
5. Every time work is done on the scraper, add a line to the upkeep log.
6. At the end of each week, each user fills the M1 sheet.
7. After day 14, run `pilot_audit` for the period, and collect the M6 numbers from Job Engine.

If a measure is clearly failing during the pilot, record it, fix the cause through a normal ticket, and note the day the fix went live. Do not hide the earlier days.

## Tests

- The three verify scripts pass on the first and on the last day of the pilot.
- The measures are checked with `pilot_audit` and the filled sheets.

## Report

`docs/evidence/R1-pilot-report.md`, numbers only, sites by letter, users by number:

- the period, the number of sites and users,
- a table: each measure M1 to M7, its target, the result, and met or not,
- per site: how its recipe was made (hand, plain, AI), runs, outcomes by kind, repairs,
- AI cost in total and per site,
- what went wrong and what was changed,
- the working numbers that should change, with the evidence,
- a plain recommendation: release 1 is accepted, or what must be fixed first.

No job text, no site names, no user names, no criteria.

## Done when

- [ ] 14 days ran with at least 5 sites and 2 users
- [ ] The report is committed, with every measure answered
- [ ] The owner wrote the acceptance decision into the report, with the date
- [ ] `PROJECT_SPEC.md` shows milestone 7 and the release acceptance table with this evidence

## Not in this ticket

- New features. Anything found goes into a new ticket or the release 2 list
- Extending the pilot silently. A longer pilot is a new decision by the owner
