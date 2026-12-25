# Job Scraper · Project spec

**Goal:** nobody checks a watched careers site by hand any more. New, matching jobs reach Job Engine within 24 hours, and no money is spent that a user did not approve.

This file is the map of the project: what is being built, in which order, and how far it is. Update the milestone ledger whenever a milestone moves.

| Read this | For |
| --- | --- |
| [AGENTS.md](AGENTS.md) | The rules every agent must follow |
| [docs/SRD.md](docs/SRD.md) | What the product must do: 82 requirements and the decisions behind them |
| [docs/SDD.md](docs/SDD.md) | How it is built: data, recipe format, fetch safety, engine, interface |
| [docs/TECH_STACK.md](docs/TECH_STACK.md) | The tools, and why each one |
| [docs/tickets/README.md](docs/tickets/README.md) | The 93 tickets, in order |
| [docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md) | What was assumed while the owner was away |
| [README.md](README.md) | How to install and run it |

## Where the project stands

Last updated: 25 December 2026.

| Area | State |
| --- | --- |
| Requirements | Complete. SRD version 1.2 |
| Design | Complete. SDD version 1.3 |
| Tickets | Written: 93. The status of each is in [docs/tickets/README.md](docs/tickets/README.md) |
| Code | Stage S1 is built, except the run on a real site (T-306). Some later-stage parts exist too |
| Tests | `uv run pytest`: 1651 passed, 1 skipped, 9 deselected. `uv run python verify_s1.py`: 16 of 16 checks passed (both 2026-12-25) |
| Hosting | Not decided. Nothing in this repository needs a cloud service |
| Job Engine's side | The new source is built on Job Engine's branch `feat/scraper-source`, not merged. The work is listed in the SRD, and its tickets are kept outside this public repository |

One mechanism was tried before the design was written: connecting only to a checked address, with Job Engine's version of `httpx`. It works. See [docs/TECH_STACK.md](docs/TECH_STACK.md).

## What is being built

```mermaid
flowchart LR
    U["User in Job Engine"] -->|"adds a careers URL"| JE["Job Engine"]
    JE -->|"register, approve, pull"| S["Job Scraper<br/>(this repository)"]
    S -->|"set-up, once per site"| R["Recipe<br/>(data, never code)"]
    R --> E["Engine<br/>no AI"]
    E -->|"GET only, checked and paced"| W["Careers site"]
    E --> V["Vacancies<br/>new, changed, closed"]
    V -->|"matching jobs and counts"| JE
```

| Part | What it does | Where |
| --- | --- | --- |
| Set-up | Works out how to read a site, once: plain analysis first, then a capped AI loop the user allowed | SDD section 12 |
| Recipe | Typed data that says where the jobs and their fields are | SDD section 5 |
| Safe fetcher | The one door to websites: address, host, robots.txt, speed and size checks | SDD section 6 |
| Engine | Replays a recipe: list pass, then detail pages | SDD section 7 |
| Collection | Decides the run's outcome and tracks every vacancy | SDD section 8 |
| Delivery | Filters loosely by the criteria a user shared, and reports what it held back | SDD section 9 |
| Interface | A private HTTP interface for Job Engine, with one service token | SDD section 10 |

Five rules shape everything: recipes are data; every request goes through one door; no AI on a schedule; the scraper holds no personal data; Job Engine stays the judge.

## Scope

| In release 1 | Not in release 1 |
| --- | --- |
| Public careers pages that plain web requests can read | Sites that need a real browser, a login or a CAPTCHA |
| One AI set-up per site, and repairs a person starts and approves | AI on a schedule, and automatic repair |
| Hand-written recipes by the operator | Generated code of any kind |
| One site list for the whole platform, managed by Job Engine's admins | Private or user-added site lists, roles inside the scraper, a separate dashboard |
| New jobs waiting in Job Engine | Emails, digests and alerts |
| One service next to Job Engine, with its own database | Any cloud service of its own |

## Milestone ledger

Release 1 is all nine rows. Work goes top to bottom, except that the experiment milestone runs beside the others as soon as its parts exist.

| ID | Milestone | Stage | Depends on | State and starting evidence | Work remaining and exit evidence |
| --- | --- | --- | --- | --- | --- |
| M0 | Foundation | S1 | — | **Done** (2026-12-25). T-001 to T-008 merged. `uv run pytest`: 424 passed, 8 skipped (modules not built yet), 1 deselected (`paid`). The `checks` workflow is green on GitHub (run 51666646516) and failed on a deliberate failing test on a temporary branch | None |
| M1 | Engine core | S1 | M0 | **Done** (2026-12-25). T-101 to T-116 merged. `uv run pytest tests/test_hostile.py`: 58 passed | None |
| M2 | Collection and vacancies | S1 | M1 | **Done** (2026-12-25). T-201 to T-212 merged. `uv run pytest tests/test_collect.py tests/test_matching.py tests/test_vacancies_apply.py tests/test_vacancies_pull.py tests/test_worker.py`: 117 passed. `uv run python verify_s1.py` collects, filters and pulls a fixture site | None |
| M3 | Stage S1 complete | S1 | M2 | **Not complete** (2026-12-25). T-301 to T-305 and T-307 merged. `uv run python verify_s1.py`: 16 of 16 checks passed. The runbook of T-308 is in [README.md](README.md). No real site has been read | T-306, which needs the owner, then the close-out of T-308. Exit: `docs/evidence/S1-reference-site.md` (not written yet) shows the collected count equal to the site's count |
| ME | Experiment | S0 | M1, parts of M2 and M4 | **In progress** (2026-12-25). E-01 and E-04 done. Code merged for E-02, E-03 and E-05, each blocked on an owner run. E-06 and E-07 not started. Needs the owner for the site list and the paid AI test | E-01 to E-07. Exit: `docs/evidence/S0-report.md` answers every S0 pass mark, and the working numbers are decided |
| M4 | AI set-up | S2 | M3 | **Not complete** (2026-12-25). T-401 to T-416 merged. `uv run python verify_s2.py` (fake AI, no network): 19 of 19 checks passed, locally and in the `checks` workflow (run 51684597250). No real AI call has been made | T-417, which needs the owner and E-07. Exit: `docs/evidence/S2-live-acceptance.md` | T-401 to T-417. Exit: `verify_s2.py` passes, and `docs/evidence/S2-live-acceptance.md` shows one real site set up inside the caps |
| M5 | Schedule and life cycle | R1 | M4 | **Done** (2026-12-25). T-501 to T-513 merged. `uv run pytest tests/test_isolation.py tests/test_contract.py`: 43 passed; every owner route answers another owner exactly like a missing object, and a route without an isolation case fails the suite. Full suite: 1935 passed | T-501 to T-513. Exit: unit tests for schedule, changes, closing, retention, switches and isolation pass |
| M6 | Repair, status and deployment files | R1 | M5 | **Done** (2026-12-25). T-601 to T-610 merged. `uv run python verify_r1.py`: 29 of 29 checks passed, locally and in the `checks` workflow (run 51713144761). [docs/RUNBOOK.md](docs/RUNBOOK.md) exists. The container image builds locally. A local run of the image, and a local `docker compose` run of `deploy/compose.scraper.yml`, both on a throwaway database, answered `/v1/health/full` with status `ok`; every container command in the runbook was tried that way. Peak memory on a fixture run: 120.7 MB, against a 400 MB limit ([R1-memory](docs/evidence/R1-memory.md)). Not run yet: memory on Linux or with two workers | None |
| M7 | Pilot | R1 | M6, ME | **Not started** (2026-12-25). T-701 merged: the audit script and its four sheet templates, tested offline. Job Engine's side is on a draft pull request (job-engine #5, not merged). Needs a chosen host, the experiments and the owner's 14-day run | T-701, T-702. Exit: `docs/evidence/R1-pilot-report.md` shows measures M1 to M7 over 14 days |

## Stage pass marks

These come from the SRD. A stage is done only when its marks are met and the evidence is in the repository.

| Stage | Pass mark | Checked by | Needs Job Engine? |
| --- | --- | --- | --- |
| S0 | On at least 8 custom-built sites, the AI writes a valid recipe for 6, each for at most 1 USD | E-06 | No |
| S0 | Seven days of replay with no AI keep recall at 95% and field accuracy at 98% | E-03 | No |
| S0 | No broken run is reported as a healthy empty one, and the hostile-page suite passes | E-04, T-116, E-05 | No |
| S1 | The reference site's jobs reach Job Engine through the new source, and the collected count equals the site's count | T-306, and Job Engine's new source | Yes |
| S1 | Matched plus held-back equals collected. No AI call is made | T-307 | No |
| S1 | Job Engine still works fully with the scraper switched off | T-308, and Job Engine's own check | Yes |
| S2 | One custom-built site goes from URL to approved recipe inside the caps | T-417 | No |
| S2 | The AI sees no search criteria, owner ids or keys | T-410, T-411, T-416 | No |
| R1 | Measures M1 to M7 hold for 14 days on at least 5 sites and 2 users | T-702 | Yes |

## Stage S1 pass marks

Stage S1 is not complete. This is what the scraper meets alone, and what still waits.

| Pass mark | Scraper side | Job Engine side |
| --- | --- | --- |
| Reference-site jobs reach Job Engine, and the collected count equals the site's count | **Not met.** Waits for T-306 (owner) | Its new source adapter: built on branch `feat/scraper-source`, not merged |
| Matched plus held-back equals collected. No AI call | Met on invented pages: `uv run python verify_s1.py`, 16 of 16 checks passed (T-307) | — |
| Job Engine works fully with the scraper off | Written: [When the scraper is off](README.md#when-the-scraper-is-off) | Its own check. Job Engine's side is not merged yet |

## Release 1 acceptance

Release 1 is accepted when these seven measures hold over the 14-day pilot.

| # | Measure | Target |
| --- | --- | --- |
| A1 | Manual checks of watched sites by users | 0 |
| A2 | Upkeep by the operator | At most 2 hours a month |
| A3 | Runs reported as "healthy, no jobs" that were really broken | 0 |
| A4 | Recall, and field accuracy | 95%, and 98% |
| A5 | Open jobs older than 24 hours that are missing in Job Engine | 0 |
| A6 | High-yield jobs that no other source delivered | At least 5 a month per user |
| A7 | AI calls made by the schedule; AI spending | 0; at most 10 USD a month |

A1 to A7 are the SRD's measures M1 to M7. The targets for A2, A6 and A7 are working values until the experiment confirms them.

## What needs the owner

| Decision or action | Blocks |
| --- | --- |
| Confirm the reference site for stage S1, and read its terms of use | T-306 |
| Supply 30 to 50 careers URLs for the census | E-02, and through it E-03 and E-06 |
| Set the AI key and prices, and allow up to 25 USD for the AI recipe test | E-06, T-417 |
| Start the live safety check. It makes at most 10 requests, to `example.com` only | E-05 |
| Decide the working numbers after the experiment | E-07 |
| Start Job Engine's side: the new source, the admins' site list page, the status page | The S1 pass marks, and the pilot |
| Choose where both services run | T-702 |
| Choose a licence for this public repository | Nothing technical |

## Release 2 and later

Kept out of release 1 on purpose. None of it has tickets yet.

| Item | Why it waits |
| --- | --- |
| A browser for sites that need one | Only if the census shows enough such sites to earn it |
| Automatic repair | Release 1 repairs only when a person asks and approves |
| Email digests and new-job alerts | Job Engine delivers in the app first |
| AI calls through Job Engine's own gateway, with shared budgets | Job Engine has to build that gateway first |
| Sites that users add for themselves, and roles inside the scraper | Release 1 has one site list, managed by Job Engine's admins |
| Templates for common job platforms | Added one by one from what the census finds |
| Filtering on seniority and language inside the scraper | Job Engine's own gates do this better today |

## How to change this plan

- A new requirement goes into the SRD first, with a decision-log line. Then the SDD, then a ticket.
- A design change goes into the SDD first, with a line in its decision table. Then the tickets it touches.
- A changed number needs evidence: a measurement, or the owner's decision with a date.
- Never change a ticket's scope while working on it. Write a new ticket.
