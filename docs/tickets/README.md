# Tickets

Every piece of work on the scraper is one ticket in this folder. A ticket is small enough for one agent to finish in one sitting, and says exactly which files to touch and how to prove it works.

**93 tickets, 9 milestones.** Release 1 is milestones 0 to 7 plus the experiment milestone.

## How to work on a ticket

1. Pick the first ticket in the tables below whose status is `todo` and whose "Depends on" tickets are all `done`. Do not skip ahead.
2. Read, in this order: [AGENTS.md](../../AGENTS.md), the ticket, and the design sections the ticket names in [SDD.md](../SDD.md).
3. Work on a branch named after the ticket, for example `t-114-engine-list-pass`. One ticket, one branch, one pull request.
4. Build what the ticket says. Follow its "Build" section step by step.
5. Run the ticket's own tests, then the whole suite: `uv run ruff check src tests` and `uv run pytest`.
6. Tick the boxes under "Done when" only when each one is really true.
7. In the same pull request, change the ticket's status in this file from `todo` to `done`.
8. Hand off with: what changed, the commands you ran and their results, and anything you could not check.

## Rules for every ticket

| Rule | Why |
| --- | --- |
| Touch only the files the ticket lists under "Files" | Small changes are easy to review and hard to get wrong |
| Do not do anything listed under "Not in this ticket" | It belongs to another ticket |
| Add no dependency | The stack is fixed in [TECH_STACK.md](../TECH_STACK.md). A new package needs the owner's yes |
| Use the names in the ticket exactly: functions, files, columns, word lists | Other tickets rely on them |
| No network, unless the ticket's header says "Network: Yes" | Tests must work offline, and real sites must not be hit by accident |
| A ticket marked "Owner needed" is not started by an agent alone | It spends money, reads real sites, or needs a decision |
| If the ticket seems wrong, or disagrees with the SDD, stop and report | Do not guess, and do not quietly change the design |
| Never weaken a test to make it pass | A failing safety test means the code is wrong |
| Never touch any cloud account or service | Hosting is not decided, and it is the owner's decision alone |

## Status words

| Word | Meaning |
| --- | --- |
| `todo` | Not started |
| `doing` | Someone is on it. Add your branch name next to it |
| `done` | Merged, and every "Done when" box is true |
| `blocked` | Cannot go on. Say why, in one line, next to it |

## Order of work

```mermaid
flowchart LR
    M0["0 Foundation"] --> M1["1 Engine core"] --> M2["2 Collection"] --> M3["3 Stage S1 done"]
    M3 --> M4["4 AI set-up"] --> M5["5 Schedule and life cycle"] --> M6["6 Repair, status, deployment"] --> M7["7 Pilot"]
    M1 --> E["E Experiment"]
    M4 --> E
    E --> M7
```

| Milestone | Stage | What exists when it is done | How it is proven |
| --- | --- | --- | --- |
| 0 · Foundation | S1 | An empty project that installs, has a database, settings, safe logs, a protected API and automatic checks | `uv run pytest`, the `checks` workflow |
| 1 · Engine core | S1 | Recipes as typed data, the safe fetcher, and the engine that replays a recipe | Unit tests and the hostile-page suite |
| 2 · Collection and vacancies | S1 | A full collection run, vacancy tracking, filtering, pulling, the task queue and the worker | Unit tests on throwaway databases |
| 3 · Stage S1 complete | S1 | The service interface, operator commands, one real site read by a hand-written recipe | `verify_s1.py`, and the evidence file of T-306 |
| E · Experiment | S0 | Measured answers: which sites can be read, how fast jobs change, whether the AI can write recipes | The evidence files, and the report of E-07 |
| 4 · AI set-up | S2 | A URL becomes an approved recipe: assessment, plain analysis, capped AI, checks, sample | `verify_s2.py`, and the evidence file of T-417 |
| 5 · Schedule and life cycle | R1 | Scheduled collection, retries, change and closing events, retention, switches, owner isolation | Unit tests |
| 6 · Repair, status and deployment | R1 | Repair, rollback, status and cost calls, container files, the runbook | `verify_r1.py` |
| 7 · Pilot | R1 | 14 days on real sites with real users | The pilot report of T-702 |

The experiment tickets belong to stage S0, which runs beside stage S1. Each one starts as soon as the parts it uses exist. E-01, E-04 and E-05 can start during milestones 1 and 2. E-02 and E-06 need parts of milestone 4.

## What the scraper cannot finish alone

Three stage pass marks need work in Job Engine's own repository: a new job source that pulls from the scraper, a site list page for admins, a status page, and a fallback for when the scraper is off. That work is listed in [SRD.md](../SRD.md) under "What the scraper needs from Job Engine". Its tickets are not in this repository, because Job Engine's code is private.

## All tickets

### Milestone 0 · Foundation

| Ticket | Title | Depends on | Size | Needs the network or the owner | Status |
| --- | --- | --- | --- | --- | --- |
| [T-001](T-001-project-scaffold.md) | Project scaffold | Nothing | Small | Network (package install only) | done |
| [T-002](T-002-settings.md) | Settings | T-001 | Small | — | done |
| [T-003](T-003-database-and-migrations.md) | Database access, migration runner and test database | T-002 | Medium | — | done |
| [T-004](T-004-migration-core-tables.md) | Migration 0001: core tables | T-003 | Small | — | done |
| [T-005](T-005-scrubbed-logging.md) | Scrubbed logging | T-001 | Small | — | done |
| [T-006](T-006-word-lists.md) | Fixed word lists | T-004 | Small | — | done |
| [T-007](T-007-api-skeleton-and-token.md) | API skeleton, health and service token | T-002, T-003, T-005 | Small | — | done |
| [T-008](T-008-ci.md) | Automatic checks on every change | T-004 | Small | — | done |

### Milestone 1 · Engine core

| Ticket | Title | Depends on | Size | Needs the network or the owner | Status |
| --- | --- | --- | --- | --- | --- |
| [T-101](T-101-recipe-models.md) | Recipe models | T-006 | Medium | — | done |
| [T-102](T-102-recipe-files.md) | Recipe files | T-101 | Small | — | done |
| [T-103](T-103-address-rules.md) | Address rules | T-001 | Medium | — | done |
| [T-104](T-104-robots-rules.md) | robots.txt rules | T-004 | Small | — | done |
| [T-105](T-105-run-budget.md) | Run budget | T-101 | Small | — | done |
| [T-106](T-106-fetcher-one-request.md) | Safe fetcher: one request | T-103, T-105, T-005, T-006 | Large | — | done |
| [T-107](T-107-fetcher-redirects-and-robots.md) | Safe fetcher: redirects and robots.txt | T-106, T-104 | Medium | — | done |
| [T-108](T-108-fetcher-pacing-and-switches.md) | Safe fetcher: pacing, daily cap and stop switches | T-107 | Medium | — | done |
| [T-109](T-109-recorded-fetcher-and-fixtures.md) | Recorded fetcher and fixture pages | T-106, T-102 | Medium | — | done |
| [T-110](T-110-json-paths.md) | JSON paths | T-001 | Small | — | done |
| [T-111](T-111-text-cleaning.md) | Text cleaning | T-001 | Small | — | done |
| [T-112](T-112-reading-values.md) | Reading values from a page | T-101, T-110, T-111 | Medium | — | done |
| [T-113](T-113-structured-data.md) | Structured job data | T-112, T-109 | Small | — | done |
| [T-114](T-114-engine-list-pass.md) | Engine: list pass | T-112, T-109 | Large | — | done |
| [T-115](T-115-engine-detail-pass.md) | Engine: detail pass | T-114, T-113 | Medium | — | done |
| [T-116](T-116-hostile-page-suite.md) | Hostile-page suite | T-108, T-115 | Medium | — | done |

### Milestone 2 · Collection and vacancies

| Ticket | Title | Depends on | Size | Needs the network or the owner | Status |
| --- | --- | --- | --- | --- | --- |
| [T-201](T-201-vacancy-keys.md) | Vacancy keys and canonical URLs | T-006 | Small | — | done |
| [T-202](T-202-sites-and-watches.md) | Sites, watches and shared criteria | T-004, T-006, T-201 | Medium | — | done |
| [T-203](T-203-recipe-storage.md) | Recipe storage and decisions | T-202, T-101 | Medium | — | done |
| [T-204](T-204-run-records-and-outcome.md) | Run records and outcome | T-202, T-114, T-005 | Medium | — | done |
| [T-205](T-205-matching.md) | The loose filter | T-202 | Small | — | done |
| [T-206](T-206-applying-run-results.md) | Applying run results to vacancies | T-201, T-204 | Large | — | done |
| [T-207](T-207-collection-run.md) | A collection run | T-108, T-115, T-203, T-205, T-206 | Large | — | done |
| [T-208](T-208-pull.md) | Pulling vacancies | T-205, T-206 | Medium | — | done |
| [T-209](T-209-task-queue.md) | Task queue | T-004, T-005, T-006 | Medium | — | done |
| [T-210](T-210-recorded-pages-store.md) | Recorded pages store | T-203, T-109, T-114 | Medium | — | done |
| [T-211](T-211-sample-run.md) | Sample run | T-115, T-203, T-204, T-210 | Medium | — | done |
| [T-212](T-212-worker.md) | Worker | T-209, T-207, T-211, T-007 | Medium | — | done |

### Milestone 3 · Stage S1 complete

| Ticket | Title | Depends on | Size | Needs the network or the owner | Status |
| --- | --- | --- | --- | --- | --- |
| [T-301](T-301-api-recipes.md) | API: recipes | T-007, T-203, T-209, T-211 | Medium | — | done |
| [T-302](T-302-api-collections-tasks-runs.md) | API: collections, tasks and runs | T-301, T-207 | Small | — | done |
| [T-303](T-303-api-pull.md) | API: pull | T-301, T-208, T-207 | Small | — | done |
| [T-304](T-304-operator-commands.md) | Operator commands | T-207, T-208, T-211, T-212, T-102 | Medium | — | done |
| [T-305](T-305-contract-file.md) | Contract file and its test | T-301, T-302, T-303, T-304 | Small | — | done |
| [T-306](T-306-reference-site-recipe.md) | Hand-written recipe for the reference site | T-304 | Medium | Network and owner | todo |
| [T-307](T-307-verify-s1.md) | Stage S1 check script | T-303, T-304, T-305, T-116 | Medium | — | done |
| [T-308](T-308-s1-runbook.md) | Stage S1 runbook and close-out | T-306, T-307 | Small | — | in progress (runbook merged; the close-out waits for T-306, the owner's reference site) |

### Milestone E · Experiment

| Ticket | Title | Depends on | Size | Needs the network or the owner | Status |
| --- | --- | --- | --- | --- | --- |
| [E-01](E-01-platform-marks.md) | Platform marks | T-001 | Small | — | done |
| [E-02](E-02-site-census.md) | Site census | T-405 | Medium | Network and owner | blocked (code merged: census script and offline tests; needs the owner's URL list and a live run) |
| [E-03](E-03-freshness-benchmark.md) | Freshness benchmark | T-115, T-202, T-304, E-02 | Medium | Network and owner | blocked (code merged: snapshot and report scripts with offline tests; needs seven days of owner-run snapshots) |
| [E-04](E-04-empty-versus-broken.md) | Empty-versus-broken test | T-204, T-114 | Medium | — | done |
| [E-05](E-05-safety-check-live.md) | Safety check on real connections | T-108 | Small | Network and owner | blocked (code merged: 8 live tests, skipped by default; the live run and the evidence numbers wait for the owner) |
| [E-06](E-06-ai-recipe-test.md) | AI recipe test | T-412, T-413, E-02 | Medium | Network and owner | blocked (code merged: test script, audit template and offline tests; the paid run of up to 25 USD and the evidence wait for the owner) |
| [E-07](E-07-experiment-report.md) | Experiment report and working numbers | E-02, E-03, E-04, E-05, E-06, T-116 | Small | Owner | todo |

### Milestone 4 · AI set-up

| Ticket | Title | Depends on | Size | Needs the network or the owner | Status |
| --- | --- | --- | --- | --- | --- |
| [T-401](T-401-migration-ai-tables.md) | Migration: AI tables | T-004, T-006 | Small | — | done |
| [T-402](T-402-ai-gateway.md) | AI gateway | T-002, T-005 | Medium | — | done |
| [T-403](T-403-ai-budget.md) | AI budget | T-401, T-002 | Medium | — | done |
| [T-404](T-404-page-view.md) | Page view for the AI | T-111, T-110, T-109 | Medium | — | done |
| [T-405](T-405-site-assessment.md) | Site assessment | T-108, T-113, T-202, E-01 | Medium | — | done |
| [T-406](T-406-recipe-checks.md) | Recipe checks | T-115, T-109 | Large | — | done |
| [T-407](T-407-sample-uses-checks.md) | The sample uses the checks | T-406, T-211, T-301, T-304 | Medium | — | done |
| [T-408](T-408-plain-analysis.md) | Plain analysis | T-405, T-406 | Medium | — | done |
| [T-409](T-409-ai-policy.md) | Policy code for AI answers | T-101, T-103 | Small | — | done |
| [T-410](T-410-ai-prompt.md) | Building the prompt | T-404, T-409, T-102 | Medium | — | done |
| [T-411](T-411-ai-setup-loop.md) | AI set-up loop | T-402, T-403, T-406, T-409, T-410 | Large | — | done |
| [T-412](T-412-setup-flow.md) | Set-up flow | T-405, T-407, T-408, T-411, T-212 | Large | — | done |
| [T-413](T-413-api-register-site.md) | API: register a site | T-412, T-305 | Medium | — | done |
| [T-414](T-414-api-setup.md) | API: start set-up and read an attempt | T-413 | Small | — | done |
| [T-415](T-415-unproven-recipes.md) | Unproven recipes | T-407, T-207 | Medium | — | done |
| [T-416](T-416-verify-s2.md) | Stage S2 check script | T-414, T-415 | Medium | — | done |
| [T-417](T-417-live-s2-acceptance.md) | Live acceptance of stage S2 | T-416, E-07 | Small | Network and owner | todo |

### Milestone 5 · Schedule and life cycle

| Ticket | Title | Depends on | Size | Needs the network or the owner | Status |
| --- | --- | --- | --- | --- | --- |
| [T-501](T-501-fetch-retries.md) | Retries in the fetcher | T-108 | Medium | — | done |
| [T-502](T-502-scheduler.md) | Scheduler | T-212, T-207 | Medium | — | done |
| [T-503](T-503-failure-streak.md) | Failure streak | T-502 | Small | — | done |
| [T-504](T-504-change-flags.md) | Change flags | T-206, T-208 | Medium | — | done |
| [T-505](T-505-closing-and-return.md) | Closing and return | T-504, T-207 | Medium | — | done |
| [T-506](T-506-weekly-reread.md) | Weekly re-read | T-504 | Small | — | done |
| [T-507](T-507-retention.md) | Retention | T-505, T-502 | Medium | — | done |
| [T-508](T-508-kill-switch-api.md) | Kill switches | T-302, T-502 | Small | — | done |
| [T-509](T-509-watch-api.md) | API: change, pause and remove a watch | T-413, T-502 | Medium | — | done |
| [T-510](T-510-owner-removal.md) | Removing an owner | T-509, T-401 | Small | — | done |
| [T-511](T-511-owner-isolation-tests.md) | Owner isolation tests | T-508, T-509, T-510, T-414 | Medium | — | done |
| [T-512](T-512-worker-limits.md) | Worker limits | T-212, T-502 | Medium | — | done |
| [T-513](T-513-pause-suggestion.md) | Pause suggestion | T-303, T-509 | Small | — | done |

### Milestone 6 · Repair, status and deployment

| Ticket | Title | Depends on | Size | Needs the network or the owner | Status |
| --- | --- | --- | --- | --- | --- |
| [T-601](T-601-versions-and-rollback.md) | Recipe versions and rollback | T-407, T-511 | Small | — | done |
| [T-602](T-602-repair.md) | Repair | T-412, T-503 | Large | — | done |
| [T-603](T-603-api-repair.md) | API: start a repair | T-602, T-414, T-511 | Small | — | done |
| [T-604](T-604-site-status-api.md) | API: site status | T-503, T-513, T-403, T-511 | Medium | — | done |
| [T-605](T-605-held-back-titles-api.md) | API: held-back titles | T-208, T-511 | Small | — | done |
| [T-606](T-606-cost-api.md) | API: AI cost | T-403, T-511 | Small | — | done |
| [T-607](T-607-full-health.md) | Full health call | T-502, T-511, T-604 | Small | — | done |
| [T-608](T-608-container-and-database-login.md) | Container, database login and memory limit | T-607 | Medium | — | done |
| [T-609](T-609-verify-r1.md) | Replay command and stage R1 check script | T-501, T-601, T-603, T-604, T-605, T-606, T-607, T-506, T-507, T-512 | Large | — | done |
| [T-610](T-610-operator-runbook.md) | Operator runbook | T-608, T-609 | Small | — | done |

### Milestone 7 · Pilot

| Ticket | Title | Depends on | Size | Needs the network or the owner | Status |
| --- | --- | --- | --- | --- | --- |
| [T-701](T-701-pilot-audit-scripts.md) | Pilot audit scripts | T-609 | Medium | — | done |
| [T-702](T-702-pilot-run-and-report.md) | Pilot run and report | T-610, T-701, E-07, T-417 | Large | Network and owner | todo |

## Tickets that need the owner

| Ticket | What the owner does |
| --- | --- |
| T-306 | Confirms the reference site, reads its terms of use, approves the sample |
| E-02 | Supplies the list of 30 to 50 careers URLs and starts the census |
| E-03 | Picks 5 to 10 sites, and checks two of them each day for 7 days |
| E-05 | Starts the live safety check: at most 10 requests, to `example.com` only |
| E-06 | Runs the paid AI test, up to 25 USD in total |
| E-07 | Decides the working numbers |
| T-417 | Runs one paid AI set-up on a real site, up to 0.50 USD |
| T-702 | Runs the 14-day pilot and decides whether release 1 is accepted |

## Where each requirement is built

Every one of the 82 requirements in [SRD.md](../SRD.md) has at least one ticket. Four are finished in Job Engine: REG-2, DEL-6, DEL-8 and DEL-9. For those, the ticket named here builds the scraper's part.

| Requirement | Stage | Built by |
| --- | --- | --- |
| REG-1 | S2 | T-413 |
| REG-2 | S2 | T-413 |
| REG-3 | S2 | T-405, T-412, E-01, E-02 |
| REG-4 | S2 | T-405, T-412, E-02 |
| REG-5 | R1 | T-413 |
| REG-6 | R1 | T-509 |
| SET-1 | S1 | T-102, T-301, T-304, T-306 |
| SET-2 | S1 | T-203, T-211, T-301, T-306, T-407, T-415 |
| SET-3 | S2 | T-412, T-414, T-416, T-417, T-603 |
| SET-4 | S2 | T-408, T-412, T-416, T-417, E-06 |
| SET-5 | S2 | T-404, T-410, T-411, T-416, T-417, E-06 |
| SET-6 | S2 | T-406, T-407, T-415, T-416, T-417, E-06 |
| SET-7 | S2 | T-411, T-416, T-417, E-06 |
| SET-8 | S2 | T-410, T-414, T-416, T-417 |
| SET-9 | S2 | T-411, T-412, T-414, T-416, T-417, E-06 |
| SET-10 | S2 | T-401, T-402, T-403, T-411, T-414, T-416, T-417, T-606, E-06 |
| RCP-1 | S1 | T-101, T-203, T-301, T-307 |
| RCP-2 | S1 | T-114, T-307 |
| RCP-3 | S1 | T-110, T-111, T-112, T-114, T-115 |
| RCP-4 | S1 | T-113, T-115 |
| RCP-5 | S1 | T-114, T-406 |
| RCP-6 | S1 | T-105 |
| RCP-7 | S1 | T-109, T-210, T-609 |
| RCP-8 | R1 | T-601 |
| COL-1 | S1 | T-207, T-209, T-212, T-302, T-304 |
| COL-2 | S1 | T-207 |
| COL-3 | S1 | T-006, T-204, T-302, E-04 |
| COL-4 | S1 | T-204, T-307, T-406, T-415, E-04 |
| COL-5 | S1 | T-204, T-302, T-306 |
| COL-6 | R1 | T-502, T-509, E-03, E-07 |
| COL-7 | R1 | T-506, E-03 |
| COL-8 | R1 | T-501, T-503 |
| COL-9 | R1 | T-508 |
| COL-10 | R1 | T-513, T-604 |
| VAC-1 | S1 | T-201 |
| VAC-2 | S1 | T-206, T-505 |
| VAC-3 | S1 | T-206, T-307, T-504 |
| VAC-4 | S1 | T-206 |
| VAC-5 | S1 | T-206 |
| VAC-6 | R1 | T-504 |
| VAC-7 | R1 | T-505, E-03 |
| VAC-8 | R1 | T-507 |
| DEL-1 | S1 | T-202, T-413, T-509 |
| DEL-2 | S1 | T-207, E-07 |
| DEL-3 | S1 | T-205, T-303 |
| DEL-4 | S1 | T-208, T-303, T-307, T-605 |
| DEL-5 | S1 | T-208, T-303, T-305 |
| DEL-6 | S1 | T-305 |
| DEL-7 | R1 | T-605 |
| DEL-8 | R1 | T-303 |
| DEL-9 | R1 | T-303 |
| REP-1 | R1 | T-602, T-603 |
| REP-2 | R1 | T-602 |
| REP-3 | R1 | T-602 |
| OPS-1 | S1 | T-308 |
| OPS-2 | S1 | T-005, T-204, T-302, T-308, T-610 |
| OPS-3 | R1 | T-604 |
| OPS-4 | R1 | T-606 |
| OPS-5 | R1 | T-607, T-610 |
| SEC-1 | S1 | T-116, T-404, T-409, T-410, T-416 |
| SEC-2 | S1 | T-103, T-106, T-116, E-05 |
| SEC-3 | S1 | T-103, T-106, T-107, T-116, E-05 |
| SEC-4 | S1 | T-106, T-116, E-05 |
| SEC-5 | S1 | T-003, T-004, T-608 |
| SEC-6 | S1 | T-101, T-116, T-307 |
| SEC-7 | S1 | T-007, T-608 |
| SEC-8 | S1 | T-005, T-210 |
| SEC-9 | S1 | T-108, T-116 |
| SEC-10 | S2 | T-409, T-411, T-416 |
| SEC-11 | S2 | T-402, T-404, T-410, T-416, T-417 |
| SEC-12 | S2 | T-403, T-411, T-416, T-417 |
| SEC-13 | R1 | T-511 |
| POL-1 | S1 | T-104, T-107, T-306 |
| POL-2 | S1 | T-108, T-501 |
| POL-3 | S1 | T-106, T-306 |
| REL-1 | S1 | T-207, T-307, T-402, T-416, T-502, T-609 |
| REL-2 | R1 | T-503, T-604, T-607 |
| REL-3 | R1 | T-512 |
| REL-4 | R1 | T-608, E-07 |
| PRV-1 | S1 | T-004, T-202, T-303, T-413, T-510, T-511 |
| PRV-2 | R1 | T-509, T-510 |
| CST-1 | S2 | T-002, T-403, T-606, E-07 |
