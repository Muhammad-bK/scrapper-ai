# Job Scraper · Requirements (SRD)

Version 1.2 · 25 December 2026. This file is the source of truth for requirements in this repository. The design that meets them is in [SDD.md](SDD.md). Version 1.2 gives site management to Job Engine's admins (decision O5).

The Job Scraper watches the careers sites Job Engine cannot read, so nobody checks them by hand. An AI works out each new site once. A plain engine then collects on a schedule with no AI, and Job Engine pulls each user's matching jobs.

- **Goal:** automate the manual check, capture high-yield jobs within 24 hours, and stay inside a spending cap. Seven measures over a 14-day pilot decide success.
- **Shape:** a separate service on the same server as Job Engine. Job Engine routes each careers URL, pulls results, and stays the judge of identity, eligibility and rating.
- **AI:** a committed part of the product, used at set-up and for approved repairs only. A failed test leads to a cheaper retry within a fixed budget.
- **Release 1:** plain-request sites, one site list managed by admins, and in-app delivery. No browser, no logins, no notifications.
- **Size:** 82 requirements in three build stages, and 41 of them make the bare-bones pipeline. All 17 points where the plan met Job Engine's rules have an agreed answer.

## Goal and success measures

The scraper exists to remove the manual checking of careers sites, and to deliver high-yield jobs while they are still worth applying to.

It serves Job Engine's own goal: help an invited job seeker find credible openings and prepare truthful CVs within a budget they control. Every requirement in this document serves one of three goals.

| Goal | What it means | Where it shows |
| --- | --- | --- |
| G1 Automate the check | After set-up, nobody visits a watched site by hand | Registration, set-up, collection, repair |
| G2 Capture high-yield jobs in time | Jobs that pass Job Engine's triage reach the user while still open | Vacancy data, filtering, delivery |
| G3 Stay credible and within budget | No silent misses, no unsafe fetching, no unapproved spending | Quality requirements |

### Success measures for release 1

The measures run over a 14-day pilot with at least 5 sites and 2 users.

| # | Measure | Target | How it is measured |
| --- | --- | --- | --- |
| M1 | Manual checks of watched sites by users | 0 | Users' own report at the end of the pilot |
| M2 | Upkeep | At most 2 hours a month | The operator's log |
| M3 | False "healthy but empty" results | 0 | Audit of every zero-result run |
| M4 | Recall and field accuracy | 95% and 98% | Audit of each site against its live page |
| M5 | Time to Job Engine | No open job older than 24 hours is missing | The operator's daily audit during the pilot |
| M6 | High-yield jobs no other source delivered | At least 5 a month per user | Jobs that pass triage and exist only in the scraper source |
| M7 | AI spending | 0 calls on schedule; at most 10 USD a month | Cost records |

A high-yield job is one that passes Job Engine's triage at the profile's minimum fit score. M2, M6 and M7 are working values, to be confirmed after the site census.

## Scope and stages

Release 1 covers public careers pages that plain web requests can read, for a small invited group.

| In release 1 | Out of release 1 |
| --- | --- |
| Careers pages and job boards that Job Engine's connectors cannot read | Boards Job Engine already reads; they stay with its connectors |
| Sites readable with plain web requests | Sites that need a real browser |
| One site list for the whole platform, managed by Job Engine's admins | Private or user-added site lists, and roles inside the scraper |
| One AI set-up per site, plus repairs a person approves | Recurring AI extraction and automatic repair |
| Hand-written recipes by the operator | Generated code of any kind |
| New jobs waiting in Job Engine | Email digests and alerts |
| Reading public pages | Logins, CAPTCHAs, paywalls and anti-bot evasion |
| Status pages inside Job Engine | A separate dashboard or separate accounts |

### Stages

| Stage | Delivers | AI | Done when |
| --- | --- | --- | --- |
| S0 Experiment | Site census, freshness benchmark, AI recipe test, empty-versus-broken test, safety spike | Yes, capped | The AI test meets its marks, or the method changes and the test repeats within its budget |
| S1 Bare-bones pipeline | Engine, one hand-written recipe, criteria filter and Job Engine intake, on a laptop | No | Fraunhofer jobs reach Job Engine with matching counts |
| S2 AI set-up | Site list, permission, investigation, validation and sample approval | Yes | One hand-built site goes from URL to approved recipe inside the caps |
| R1 Pilot | Schedule, change check, life cycle, repair and status pages, on the shared server | Set-up only | The seven success measures hold for 14 days |

S0 and S1 run in parallel. S1 needs 41 of the 82 requirements and no AI.

Release 2 holds what waits: digests, alerts, automatic repair, a browser if a site earns one, and AI calls through Job Engine.

## How it works

Set-up runs once per site and is the only step that may use AI. A repair is the same step, started again by an admin. Collection repeats on the interval with no AI.

```mermaid
flowchart TD
    subgraph A["Job Engine · add a site"]
        a1["An admin adds careers URLs<br/>one list for the platform"] --> a2["Route by platform<br/>plain rules, no AI"]
        a2 -->|supported board| a3["Job Engine connector"]
    end
    subgraph B["Scraper · set-up, once per site"]
        b1["Assess the site<br/>robots.txt, structure, size"] --> b2["Write the recipe<br/>AI once, or by hand"] --> b3["Approve a sample<br/>an admin checks real jobs"]
    end
    subgraph C["Scraper · every interval, no AI"]
        c1["Collect<br/>list first, then new details"] --> c2["Track each vacancy<br/>new, changed, closed"] --> c3["Filter for each profile<br/>report what was held back"]
    end
    subgraph D["Job Engine · intake"]
        d1["Pull matches<br/>with counts and outcome"] --> d2["Gates and rating<br/>Job Engine decides"] --> d3["New jobs wait in the app"]
    end
    a2 -->|not a supported board| b1
    b3 --> c1
    c3 --> d1
```

"Write the recipe" is the only step that may use AI.

Job Engine owns the first and last band, and the scraper owns the two in the middle. A supported board never reaches the scraper, because Job Engine's own connector reads it.

### Who does what

Job Engine has two roles, admin and user.

| Who | Does |
| --- | --- |
| An admin | Adds sites, and decides about each one: AI cost, the sample, repair, roll-back, interval, pause and removal |
| Every onboarded profile | Gets the jobs of every active site, filtered by the criteria its user chose to share |
| A user | Chooses which criteria their profile shares, and sees what the filter held back |

The scraper has no roles of its own. It sees only opaque ids: one that stands for the platform's admins, and one for each profile. Job Engine decides who may do what.

## Functional requirements

There are 59 functional requirements: 27 for the bare-bones pipeline (S1), 12 for AI set-up (S2) and 20 for the pilot (R1).

The last column names the earlier requirement row or the decision each one comes from. "New" marks a requirement that neither had. Earlier AI rows are quoted by their release 1 numbers.

### Registration and routing

| ID | Requirement | Stage | From |
| --- | --- | --- | --- |
| REG-1 | An admin adds careers URLs to the platform's site list in Job Engine, one or several at a time | S2 | WEB-01, WEB-05, O5, D8.8 |
| REG-2 | Job Engine routes each URL by plain rules: a supported board goes to its own connector, anything else to the scraper | S2 | D4.3, EXE-11 |
| REG-3 | The scraper assesses a new site with no AI: robots.txt, reachability, platform marks, structured job data, sitemap and size | S2 | WEB-03 |
| REG-4 | The scraper reports a site as unsupported, with the reason, when it needs a login or a browser, or is disallowed | S2 | FR-12 |
| REG-5 | A site the scraper already holds is recognised, and its recipe is reused. Job Engine adds one watch per onboarded profile to an active site | R1 | WEB-04, D5.3, O5 |
| REG-6 | An admin pauses, resumes or removes a site. Removing a profile's watch deletes that profile's criteria | R1 | D5.13, O5 |

### Set-up and AI

| ID | Requirement | Stage | From |
| --- | --- | --- | --- |
| SET-1 | The operator can supply a hand-written recipe for any site | S1 | D4.8, D8.9 |
| SET-2 | An admin previews extracted jobs and approves them before a recipe goes live | S1 | WEB-11, WEB-12 |
| SET-3 | Before paid AI work on a site, an admin sees the maximum cost and gives permission | S2 | WEB-07 |
| SET-4 | Set-up tries the cheapest method first: plain analysis, then one AI call, then a capped loop, then a stronger model | S2 | O1, D7.10, D7.11 |
| SET-5 | The AI proposes a recipe from sanitised page views, within caps on calls, fetches, time and cost | S2 | AI-01 to AI-04, AI-09 |
| SET-6 | Every proposed recipe is run against the live site and validated before the user sees it | S2 | AI-05 |
| SET-7 | The AI may revise a failed recipe within the same caps | S2 | AI-06 |
| SET-8 | An admin may add a plain-language hint or a corrected URL | S2 | AI-07, WEB-13 |
| SET-9 | When a cap is reached, set-up stops and reports what it tried | S2 | AI-10 |
| SET-10 | Every AI call records its model, tokens and cost against the site | S2 | FIN-01 |

### Recipe and engine

| ID | Requirement | Stage | From |
| --- | --- | --- | --- |
| RCP-1 | A recipe is typed, versioned data. The engine rejects anything outside the schema | S1 | EXE-01, SEC-05 |
| RCP-2 | One shared engine replays recipes with no AI call | S1 | EXE-02, AI-08 |
| RCP-3 | The engine supports fetching, list extraction, field extraction, detail pages, pagination and validation | S1 | EXE-03, EXE-05, EXE-07 to EXE-09 |
| RCP-4 | The engine reads structured job data when a page carries it | S1 | EXE-06 |
| RCP-5 | Each recipe declares its anchors, its empty-page marker and, where the site has one, a count source | S1 | D6.4, D6.5 |
| RCP-6 | Every run stops at limits on pages, requests, bytes and time | S1 | EXE-10 |
| RCP-7 | Each approved recipe keeps recorded pages, and engine changes are replayed against them | S1 | D8.6 |
| RCP-8 | Recipes keep versions, and an admin can roll back to the previous one | R1 | KNO-02, REP-08 |

### Collection and monitoring

| ID | Requirement | Stage | From |
| --- | --- | --- | --- |
| COL-1 | An admin or Job Engine can start a collection on demand | S1 | MON-01, MON-04 |
| COL-2 | A run starts with a list pass, and fetches details only for new or changed vacancies | S1 | D6.2 |
| COL-3 | Every run ends with one of six outcomes and a reason code | S1 | REP-01, REP-03, D6.7 |
| COL-4 | A zero-result run counts as healthy only when the recipe's anchors or its empty-page marker are present | S1 | REP-02, D6.5 |
| COL-5 | Each run records the collected count, the site's own count when known, and whether the two agree | S1 | D6.4 |
| COL-6 | Active sites are collected on an interval: 6 hours by default, from 1 hour to 7 days per site | R1 | MON-02, MON-03, D4.1, D6.1 |
| COL-7 | Known vacancies are read again every 7 days | R1 | D6.3 |
| COL-8 | Transient errors are retried three times with back-off. Three failed runs mark the site "needs attention" | R1 | D6.8, D6.9 |
| COL-9 | A kill switch stops one site or all collection | R1 | New |
| COL-10 | The scraper suggests pausing a site with no match in 60 days | R1 | D6.13 |

### Vacancy data and identity

| ID | Requirement | Stage | From |
| --- | --- | --- | --- |
| VAC-1 | A vacancy is identified by the site's posting ID, else its canonical URL, else a flagged weak key | S1 | D5.4 |
| VAC-2 | Each vacancy stores first seen, last seen, the site's own dates and an open or closed status | S1 | MON-05 to MON-07 |
| VAC-3 | An unchanged vacancy is never reported as new | S1 | MON-08 |
| VAC-4 | A vacancy with no full description is held back and counted as incomplete | S1 | D5.7 |
| VAC-5 | Vacancies already listed at set-up are marked, and their age shows as unknown | S1 | D5.8, D5.9 |
| VAC-6 | Changes to title, location, contract type, pay or closing date are flagged with the changed fields | R1 | D5.5 |
| VAC-7 | A vacancy closes after two complete collections without it. A return is flagged | R1 | D5.6 |
| VAC-8 | Text is kept for 90 days after closing, and keys and dates for 12 months | R1 | D5.13 |

### Filtering and delivery

| ID | Requirement | Stage | From |
| --- | --- | --- | --- |
| DEL-1 | Each user chooses which search criteria their profile shares with the scraper | S1 | D4.6 |
| DEL-2 | On sites of up to 300 jobs the scraper collects everything. Above that, shared criteria narrow the collection | S1 | D4.5 |
| DEL-3 | The scraper returns vacancies that match the shared criteria loosely. Unknown values are kept | S1 | D4.7, D7.6 |
| DEL-4 | Every pull returns counts of collected, matched, held-back and incomplete vacancies | S1 | D7.7 |
| DEL-5 | Job Engine pulls by cursor, and a repeated pull is safe | S1 | JIN-05, D7.1 |
| DEL-6 | Scraper jobs enter Job Engine as one more source, and pass its gates, de-duplication and rating | S1 | JIN-06, JIN-07, D7.5 |
| DEL-7 | Job Engine can list the titles a profile's watch held back | R1 | D7.7 |
| DEL-8 | Job Engine shows the new jobs per site since the user's last visit | R1 | JIN-11, O3 |
| DEL-9 | A scraper job's page shows its source site, first seen and last seen | R1 | New, D5.8 |

### Repair

| ID | Requirement | Stage | From |
| --- | --- | --- | --- |
| REP-1 | An admin can start a re-investigation. The AI receives the old recipe, the failure evidence and an optional hint | R1 | REP-05, D6.10 |
| REP-2 | A repaired recipe is validated on the live site and the recorded pages, then needs approval | R1 | REP-06, REP-07, SEC-14 |
| REP-3 | The last working recipe stays active until the new one is approved | R1 | REP-04 |

### Status, cost and operations

| ID | Requirement | Stage | From |
| --- | --- | --- | --- |
| OPS-1 | Job Engine keeps working when the scraper is off or failing | S1 | JIN-09 |
| OPS-2 | The scraper keeps a record of every run, and scrubbed diagnostic logs | S1 | KNO-04, FIN-06 |
| OPS-3 | Job Engine shows each site's state, last outcome, last success and next run | R1 | JIN-08, WEB-09, D6.15 |
| OPS-4 | Job Engine shows AI cost per site and for the month | R1 | FIN-04 |
| OPS-5 | A health call reports the state of the scheduler and the database | R1 | D6.14 |

## Data contract

Job Engine sends criteria and pulls vacancies. The scraper never calls Job Engine in release 1.

### Vacancy fields

| Field | Rule | Set by |
| --- | --- | --- |
| Title, URL, description | Required. A vacancy missing one is held back | The site |
| Company | From the site, else the site's name | The site or the scraper |
| Location | Optional, raw text | The site |
| Posting ID | Optional, as the site gives it | The site |
| Posted, updated and closing dates | Optional, ISO dates, never guessed | The site |
| Employment type, work arrangement, department, pay, language | Optional, raw text | The site |
| Vacancy key and key strength | Posting ID, canonical URL or weak key | The scraper |
| First seen, last seen, status | Always present | The scraper |
| Present at set-up, changed fields | Flags for age and for changes | The scraper |
| Site id, recipe version | Always present | The scraper |

Missing optional values stay empty. Descriptions are plain text, capped at 50,000 characters. The scraper cleans text and leaves interpretation to Job Engine.

### Shared criteria

A profile's watches can share seven kinds of search criteria: role keywords, excluded title keywords, locations, a remote flag, employment types, seniority and languages. The profile's user chooses which ones.

A vacancy matches when a role keyword appears in its title or text and no excluded keyword appears in its title. A location or contract type the scraper cannot read counts as a match.

### Coverage, outcome and reason

| Item | Values |
| --- | --- |
| Coverage counts | Collected, the site's own count when known, matched, held back, incomplete |
| Completeness | Verified against the site's count, or unverified |
| Outcome | Results, successful empty, skipped or unconfigured, authentication error, partial coverage, total failure |
| Reason code | Blocked, disallowed by robots.txt, structure changed, timed out, rate limited, validation failed, unsupported, limit reached, stopped by kill switch, site error |

The six outcomes are the ones Job Engine's spec already names. The reason code is the only addition. The design added the last three reasons (SDD decision X18).

### Service calls

| Call | Purpose | Stage |
| --- | --- | --- |
| Pull vacancies | Matches after a cursor, with coverage and outcome | S1 |
| Start a collection | Run one site now | S1 |
| Load a recipe | Store a hand-written recipe | S1 |
| Approve or reject a sample | Put a recipe live, or send it back | S1 |
| Register a site and watch | Add a URL, or add a profile's watch to a known site with the criteria that profile shares | S2 |
| Start set-up or repair | Begin a capped AI investigation | S2 |
| Site status | State, last outcome, last success, next run, cost | R1 |
| Held-back titles | Titles the filter did not send | R1 |
| Change a watch | Criteria, interval, pause, resume, remove | R1 |
| Remove an owner | Delete all data held for one owner | R1 |
| Health | Scheduler and database state | R1 |

Every call carries the service token and a version. The scraper knows each owner only by an opaque id. Job Engine uses one id for the platform's admins and one for each profile.

## Quality requirements

There are 23 quality requirements: 14 for the bare-bones pipeline, 4 for AI set-up and 5 for the pilot.

Safety comes first because the scraper fetches addresses that people type in, from the host that also holds Job Engine.

### Safety

| ID | Requirement | Stage | From |
| --- | --- | --- | --- |
| SEC-1 | All site content is untrusted data, never instructions | S1 | SEC-01 |
| SEC-2 | The fetcher resolves each address, refuses private, loopback and link-local ranges, and pins the address it checked | S1 | SEC-03, SEC-04, D7.14 |
| SEC-3 | Requests go only to a site's approved hosts over HTTP or HTTPS, and every redirect is checked again | S1 | D7.14, D7.15 |
| SEC-4 | Every response is limited in size, time and content type | S1 | SEC-10 |
| SEC-5 | The scraper has its own database and role, with no access to Job Engine's data | S1 | SEC-02, D7.18 |
| SEC-6 | No generated code runs. Recipes are data | S1 | SEC-05 |
| SEC-7 | One service token authenticates Job Engine, and the service is not reachable from the internet | S1 | JIN-02, D7.3 |
| SEC-8 | Logs, evidence and recorded pages are scrubbed of secrets and query strings | S1 | SEC-12 |
| SEC-9 | The scraper only reads approved pages. It submits no forms and sends no messages | S1 | SEC-11 |
| SEC-10 | Policy code checks every request the AI makes | S2 | SEC-06, D7.13 |
| SEC-11 | The AI never receives keys, owner ids, search criteria or other sites' data | S2 | SEC-07, SEC-08, D7.12 |
| SEC-12 | AI spending is bounded before each call: per attempt, per site per month and in total per month | S2 | FIN-02, FIN-03 |
| SEC-13 | Each owner's watches and criteria are isolated from other owners | R1 | SEC-09 |

### Politeness to sites

| ID | Requirement | Stage | From |
| --- | --- | --- | --- |
| POL-1 | robots.txt is obeyed, and a disallowed site is reported as blocked | S1 | SEC-13, D7.16 |
| POL-2 | A site gets at most one request every two seconds and 2,000 a day. Retry-After is honoured | S1 | D6.12 |
| POL-3 | The scraper uses an honest user agent, and no logins, CAPTCHAs, proxies or evasion | S1 | D7.16 |

### Reliability

| ID | Requirement | Stage | From |
| --- | --- | --- | --- |
| REL-1 | Scheduled collection makes no AI call | S1 | AI-08 |
| REL-2 | A failure is visible in Job Engine within one interval | R1 | D6.14 |
| REL-3 | One collection runs per site at a time, and two in total | R1 | D6.12 |
| REL-4 | The service fits in 512 MB of memory on the shared host | R1 | Working value |

### Privacy and cost

| ID | Requirement | Stage | From |
| --- | --- | --- | --- |
| PRV-1 | The scraper stores an opaque owner id and the shared criteria, never names, emails, CVs or ratings | S1 | D7.4 |
| PRV-2 | Removing a watch deletes its criteria. Removing an owner deletes all of that owner's data | R1 | D5.13 |
| CST-1 | Working caps are 0.50 USD per attempt, 2 USD per site per month and 10 USD in total per month | S2 | D7.9 |

The caps and the memory limit are working values. The experiment replaces them with measured ones.

## What the scraper needs from Job Engine

Job Engine is a separate project with its own repository and rules. This section lists only what the two projects agreed at their boundary.

### What Job Engine does for release 1

| ID | Job Engine must | Stage |
| --- | --- | --- |
| JE-1 | Store a posting key, a canonical URL, first seen and the source's own dates on each job | S1 |
| JE-2 | Read the scraper as one more job source: pull by cursor, and record coverage and outcome | S1 |
| JE-3 | Never fetch a scraper job's URL to fill its description | S1 |
| JE-4 | Extend its admin-managed source list: an admin pastes URLs, supported boards go to its own connectors and the rest to the scraper. Open one watch per onboarded profile on each active site | S2 |
| JE-5 | Read every board it supports, in each region where that board is hosted | S2 |
| JE-6 | Let each user choose which search criteria their profile shares | S2 |
| JE-7 | Show site pages. For admins: status, sample approval, repair, interval, pause and costs. For each user: new jobs per site and held-back titles | R1 |
| JE-8 | Record the agreements below in its own spec before code relies on them | S1 |

### What can wait

| ID | Change |
| --- | --- |
| JE-9 | An AI gateway with budgets, which the scraper then calls instead of holding its own key |
| JE-10 | A scheduled digest that includes scraper jobs |
| JE-11 | New-job alerts |
| JE-12 | The shared host chosen, sized and proven before real data |

The pilot depends on JE-12. Until the shared host exists, both systems run on a laptop with made-up profiles.

### Agreements at the boundary

| # | Topic | Agreement | Decided by |
| --- | --- | --- | --- |
| C1 | AI calls and budgets | A capped key in the scraper now, Job Engine's gateway later | D7.8, D7.9 |
| C2 | Where it runs | One shared host. A laptop until it exists | D4.4 |
| C3 | Delivery | In the app, on a 6-hour default. A digest follows later | O3, D6.1 |
| C4 | Job identity | Posting ID, then canonical URL. Job Engine stores both | D5.4, JE-1 |
| C5 | Browser automation | None in release 1 | O2 |
| C6 | Deployment | One more container on the same host | D4.4, D7.22, JE-8 |
| C7 | Which sites may be added | Admins add sites. Yield is reported, and empty sites get a pause suggestion | O5, D6.13 |
| C8 | Who manages site lists | One list for the whole platform, managed by Job Engine's admins | O5 |
| C9 | Work order | The scraper is built in parallel with Job Engine's own work | O4 |
| C10 | Who calls whom | Job Engine pulls | D7.1 |
| C11 | Who filters | A loose filter in the scraper with coverage counts. Job Engine judges | D4.5, D4.7, D7.6 |
| C12 | Sharing across accounts | Sites, recipes and collections are shared by the platform. Each profile's criteria and results are private | O5, D5.3 |
| C13 | Where scraper jobs enter | As one more source | D7.5, JE-2 |
| C14 | What a job's age means | First seen, last seen and the site's dates travel separately | D5.8, JE-1 |
| C15 | Description fetching | Full descriptions only. Job Engine never fetches scraper URLs | D5.7, JE-3 |
| C16 | How success is measured | By measures M1 to M7, not by speed | D4.2, D8.1 |
| C17 | Run outcomes | Job Engine's six outcomes plus a reason code | D6.7 |

## Acceptance

Each stage has pass marks that can be checked, and a failed AI test leads to a capped retry.

### Pass marks by stage

| Stage | Pass marks |
| --- | --- |
| S0 Experiment | On at least 8 hand-built sites, the AI writes a valid recipe for 6, each for at most 1 USD |
| S0 Experiment | Seven days of replay with no AI keep recall at 95% and field accuracy at 98% |
| S0 Experiment | No broken run is reported as a healthy empty one, and the hostile-page suite passes |
| S1 Bare-bones pipeline | Fraunhofer jobs reach Job Engine through the new source, and the collected count equals the site's count |
| S1 Bare-bones pipeline | Matched plus held-back equals collected. No AI call is made |
| S1 Bare-bones pipeline | Job Engine still works fully with the scraper switched off |
| S2 AI set-up | One hand-built site goes from URL to approved recipe inside the caps |
| S2 AI set-up | The AI sees no search criteria, owner ids or keys |
| R1 Pilot | Measures M1 to M7 hold for 14 days on at least 5 sites and 2 users |

### If the AI test misses its marks

The AI part stays in the product. A miss changes the method, not the goal.

1. Change one thing: the page view, the prompt, the loop size or the model.
2. Run the test again on the same sites.
3. Stop after three rounds or 25 USD, and bring the results to the owner.

Hand-written recipes cover the pilot sites in the meantime, so the rest of the pipeline keeps moving.

### How it is tested

| Method | What it proves |
| --- | --- |
| Recorded pages, replayed on every engine change | An engine change does not break an approved recipe |
| Live smoke checks, within authorised scope | The recipe still matches the real site |
| Hostile-page suite | Planted instructions, redirects to private addresses, and oversized or slow responses are refused |
| Contract tests on a disposable database | Job Engine and the scraper agree on the data contract |

No test points at real profiles or a shared database. Paid AI calls happen only inside the caps above.

## Decision log

Seventy-three questions are settled. The owner answered thirteen: eight in round 4 and five product-shaping ones. The other 60 were picked against the goal.

Each pick had to pass three tests: it serves the goal, it fits Job Engine's written rules, and it costs the least. Round 4 holds the owner's earlier answers.

### Owner decisions

| # | Question | Answer | Effect |
| --- | --- | --- | --- |
| O1 | What happens if the AI test fails? | Keep trying with AI, while staying cost efficient | The AI stays in the product. A miss changes the method inside a fixed budget |
| O2 | Does release 1 include a browser? | No | Sites that need one are reported as unsupported |
| O3 | How do new jobs reach the user? | In the app only | No email and no alerts in release 1 |
| O4 | Does the scraper wait for Job Engine's milestones? | No. It runs in parallel, with small slices | Three Job Engine slices move forward |
| O5 | Who adds and manages sites? | Admins only, in one list for the whole platform. Decided on 25 December 2026, after Job Engine built admin-managed sources | Every onboarded profile gets the jobs of every active site, filtered by its own criteria. This replaces the "any user" part of D4.8 and the private lists of D5.3 and D7.23 |

### Round 4: the owner's earlier answers

| # | Question | Answer |
| --- | --- | --- |
| D4.1 | How often are sites collected? | The interval is set per site, and is as short as cost allows |
| D4.2 | What is success? | Manual effort automated and high-yield jobs captured at the right time, not time saved |
| D4.3 | Which sites does the scraper cover? | Only sites Job Engine cannot read |
| D4.4 | Where do the two systems run? | On one shared server |
| D4.5 | How much does the scraper collect? | Everything below a size limit (working value 300 jobs), coarse filters above |
| D4.6 | Which search criteria reach the scraper? | The user chooses how much to share |
| D4.7 | Who decides relevance? | Job Engine decides. The scraper filters by the user's criteria before sending |
| D4.8 | Who may add sites? | Any user, and only their own profiles see the jobs. For now the user is also the admin, with access to the code. Replaced in part by O5: admins add sites |

### Round 5: vacancy data

| # | Question | Options weighed | Pick | Why |
| --- | --- | --- | --- | --- |
| D5.1 | What does "the right time" mean? | Within an hour, within 24 hours, within a week | In Job Engine within 24 hours of appearing, while still open | It suits daily job hunting, and an hourly target multiplies load on sites |
| D5.2 | What is a high-yield job? | Any collected job, any filtered match, a job that passes triage | A job that passes triage at the profile's minimum fit score | Job Engine already computes it |
| D5.3 | What is shared between users? | Nothing, recipe and collection, everything | Recipe and collection are shared. Watches, criteria and results are private | A site is fetched once, and no user sees another's interest |
| D5.4 | What identifies a vacancy? | The company, title and location hash, the URL, the posting ID | Posting ID, then canonical URL, then a flagged weak key | Job Engine asks for this order, and a title-based key merges distinct jobs |
| D5.5 | What happens when a vacancy changes? | Ignore it, replace it silently, update and flag it | Update it and flag changes to title, location, contract type, pay or closing date | These five fields can change whether the user applies |
| D5.6 | When is a vacancy closed? | First absence, two absences, a time limit | After two complete collections without it | One absence can be a paging fault |
| D5.7 | What about a vacancy with no full description? | Send it anyway, let Job Engine fetch it, hold it back | Hold it back and count it as incomplete | Rating needs full text, and Job Engine must not fetch for the scraper |
| D5.8 | What is a vacancy's age? | The site's posted date, first seen, the two merged | First seen, with the site's dates carried separately | Sites repost and backdate, and first seen is the date the scraper controls |
| D5.9 | What about jobs listed when a site is set up? | Skip them, send them as new, send them marked | Send them, marked "age unknown" | They may still be open, but they are not new |
| D5.10 | Which fields are required? | Title and URL, plus description, plus company and location | Title, URL and description | Company falls back to the site's name, and location is often absent |
| D5.11 | Who interprets the text? | The scraper normalises it, Job Engine interprets it | The scraper cleans text only | One place decides meaning, so the two cannot disagree |
| D5.12 | What format is the description? | Raw HTML, Markdown, plain text | Plain text, capped at 50,000 characters | Job Engine's rating reads plain text, and a cap bounds storage |
| D5.13 | How long is data kept? | Forever, 30 days, 90 days and 12 months | Text for 90 days after closing, keys and dates for 12 months | Kept keys stop a reposted job from showing as new |

### Round 6: collection and health

| # | Question | Options weighed | Pick | Why |
| --- | --- | --- | --- | --- |
| D6.1 | What is the interval? | Fixed daily, fixed hourly, configurable | 6 hours by default, from 1 hour to 7 days per site | It leaves room for failed runs inside the 24-hour target |
| D6.2 | How does a run fetch? | Every page each time, the list first | A list pass, then details only for new or changed keys | A steady site costs a few requests per run |
| D6.3 | How are edits to known jobs found? | Never, on every run, periodically | Known jobs are read again every 7 days | Edits are rare, and a weekly pass bounds the load |
| D6.4 | How is completeness checked? | Trust the recipe, compare with the site's count | Compare with the site's own count when one exists. Otherwise mark the run unverified and watch for sudden drops | A count is the only independent evidence of coverage |
| D6.5 | When is zero jobs a healthy result? | Always, never, with proof | Only with the recipe's anchors or the empty-page marker present | An empty page and a broken page look the same otherwise |
| D6.6 | When is a recipe trusted? | Once it fits the schema, once it extracts a real job | It stays "unproven" until it extracts a real job | A recipe written against an empty page has never been tested |
| D6.7 | Which run outcomes exist? | The scraper's own set, the spec's six | The spec's six outcomes plus a reason code | Job Engine needs no translation |
| D6.8 | How are passing errors retried? | No retry, three tries, no limit | Three tries with back-off, honouring Retry-After | It absorbs blips without hammering a site |
| D6.9 | What happens after repeated failure? | Keep the schedule, stop, slow down | After three failed runs, mark "needs attention" and retry daily with no AI | The user is told, and the site is not pressed |
| D6.10 | How does repair start? | Automatically, by hand | Manual start, sample approval and rollback | Automatic repair spends money unseen, so it waits for release 2 |
| D6.11 | Who schedules collection? | Job Engine, the scraper | The scraper schedules. Job Engine pulls when one of its runs starts | Job Engine does not schedule collection |
| D6.12 | How hard may a site be pressed? | No limit, limits per site | One request every 2 seconds, 2,000 a day per site, two collections at once | It is polite to sites and light on the shared host |
| D6.13 | What about a site that never matches? | Keep it, remove it, suggest a pause | Suggest a pause after 60 days with no match | It keeps empty sites from piling up without overriding the user |
| D6.14 | How is scraper health seen? | Logs only, a health call and status | A health call, and status shown in Job Engine | The user has one place to look |
| D6.15 | Which states can a site have? | Three, eight | Eight: registered, setting up, awaiting approval, active, needs attention, paused, unsupported, retired | Each state has a different next action |

### Round 7: interface, AI, safety and build

| # | Question | Options weighed | Pick | Why |
| --- | --- | --- | --- | --- |
| D7.1 | Who calls whom? | The scraper pushes, Job Engine pulls | Job Engine pulls with a cursor | Job Engine stays in control and works with the scraper off |
| D7.2 | What is the interface? | Shared database tables, HTTP | A versioned HTTP interface on the private network | The two projects release independently |
| D7.3 | How does Job Engine prove who it is? | Nothing, one token, a token per user | One service token that can be rotated | There is one caller |
| D7.4 | What does the scraper know about a user? | Account details, an opaque id | An opaque owner id and the shared criteria only | The scraper cannot leak what it never holds |
| D7.5 | Where do scraper jobs enter Job Engine? | A separate path, a new source | A new source behind the existing connector contract | Gates, de-duplication and rating apply unchanged |
| D7.6 | How strict is the scraper's filter? | Strict on every criterion, loose | Loose: a role keyword in title or text, no excluded title keyword, unknowns kept | A missed good job costs more than one extra rating |
| D7.7 | How is filtering made visible? | Not at all, counts, counts and titles | Counts in every pull, held-back titles on request | The user can audit the filter without reading every job |
| D7.8 | Where do AI calls run? | Through Job Engine now, in the scraper | A capped key in the scraper until Job Engine's gateway exists | Job Engine's gateway does not exist yet, and waiting would block set-up |
| D7.9 | What are the AI spending caps? | No cap, a cap per attempt, three levels | 0.50 USD per attempt, 2 USD per site per month, 10 USD in total per month | Every charge has a bound before it starts |
| D7.10 | How does set-up proceed? | The full AI loop first, the cheapest step first | Plain analysis, then one call, then a loop capped at 8 calls and 15 page fetches | Many sites need no loop, and some need no AI |
| D7.11 | Which model writes recipes? | The strongest, the cheapest | The cheapest model that passes. A stronger one only after a failure | Cost follows difficulty |
| D7.12 | What does the AI see? | Raw pages, sanitised views | Sanitised page structure, the recipe schema, errors and the user's hint | Less text lowers cost and leaves less room for planted instructions |
| D7.13 | What can the AI do? | Run code, browse freely, two actions | Ask for a page on approved hosts, and submit a recipe | Two actions are easy to police |
| D7.14 | How is fetching made safe? | Trust the URL, check the address | Resolve, check and pin addresses. Deny private ranges, re-check redirects, cap size and time | A typed URL must not reach the host's own network |
| D7.15 | Which hosts may be fetched? | Any, the site's domain, plus approved hosts | The site's domain, plus hosts an admin approves at set-up | Careers pages often sit on a second domain |
| D7.16 | How does the scraper treat site rules? | Ignore them, obey them | Obey robots.txt and use an honest user agent. No logins, CAPTCHAs or evasion | It keeps collection defensible |
| D7.17 | What can a recipe express? | Generated code, XPath, three selector kinds | CSS selectors, JSON paths and regular expressions | They cover HTML and JSON sites with nothing executable |
| D7.18 | Where is data stored? | Job Engine's database, a second server, its own database | Its own database and role on the shared PostgreSQL server | It isolates the data without a second server |
| D7.19 | Which stack? | A new stack, Job Engine's | Python, FastAPI, psycopg and httpx | One owner maintains both projects |
| D7.20 | Build or adopt the engine? | Adopt a crawler framework, build a small one | A small engine of its own. An existing library only in the experiment | The safety rules must hold on every request |
| D7.21 | How are tasks queued? | A broker, memory, a database table | A task table with leases in PostgreSQL | It survives restarts, and a broker is more than this scale needs |
| D7.22 | How is it deployed? | A second host, one more container | One more container in the same Compose project, not public | It costs least and has one place to operate |
| D7.23 | Where is the user interface? | A scraper web app, pages in Job Engine | Two pages in Job Engine: the admin's site list and the site detail | Users have one product to learn |

### Round 8: proof, pilot and operation

| # | Question | Options weighed | Pick | Why |
| --- | --- | --- | --- | --- |
| D8.1 | How is success measured? | Time saved, outcome measures | Seven outcome measures over a 14-day pilot | The owner defined success as automated effort and well-timed jobs |
| D8.2 | How large is the pilot? | One site and one user, 5 and 2, 20 and 10 | At least 5 sites and 2 users | It is enough to test sharing and isolation |
| D8.3 | When does the AI test pass? | Any working recipe, 6 of 8 | A valid recipe for 6 of 8 hand-built sites, each for at most 1 USD | It proves the idea on hard sites at a known price |
| D8.4 | What if it does not pass? | Drop the AI, retry without limit, capped retries | Three rounds or 25 USD, then back to the owner | The owner asked to keep trying while staying cost efficient |
| D8.5 | What is the site census for? | Deciding whether to build the AI, choosing test sites | It picks the test sites and ranks adapters | The AI part is already committed |
| D8.6 | How is it tested? | Live sites only, recorded pages only, both | Recorded pages, live smoke checks, a hostile-page suite and contract tests | Recorded pages are repeatable, and live checks catch drift |
| D8.7 | Where does the code live? | Inside Job Engine, its own repository | Its own repository and spec | Both projects keep scraping in a separate project |
| D8.8 | How are sites added? | One at a time, several at once | Paste several URLs at once | The user starts with a list |
| D8.9 | Who operates it? | A separate admin, the owner | The owner operates and repairs it, with code access | The owner said the user is the admin for now |

## Open items and risks

No open item blocks the start of S0 or S1. Six items stay open, and each has a point where it closes.

### Open items

| Item | Why it is open | Closes when |
| --- | --- | --- |
| Working numbers: the size limit, the caps, the memory limit and three measures | They are estimates, not measurements | The site census and the experiment report |
| How fast jobs appear and vanish on real sites | The evidence is a one-day snapshot | The freshness benchmark in S0 |
| The earlier feasibility assessment | It was referenced but never available | The owner shares it, or S0 replaces it |
| The shared host | It is not chosen, and real CVs wait for Job Engine's own hosting and recovery checks | Job Engine reports those checks as done |
| Each site's terms of use | They need a human reading per site | An admin confirms at sample approval |
| Drift between the scraper's filter and Job Engine's gates | Two filters can disagree over time | Held-back titles are reviewed during the pilot |

### Risks

| Risk | Effect | Response |
| --- | --- | --- |
| A site changes its pages | The recipe stops matching | Anchors and count checks flag it. Repair is started by hand |
| A site blocks automated readers | No jobs from that site | The block is reported, never worked around |
| The AI test misses its marks | AI set-up arrives later | Capped retries, with hand-written recipes covering the pilot |
| One host carries both services | A scraper fault could touch Job Engine | Fetch safety rules, a separate database role and a memory limit |
| The loose filter sends too much | Job Engine rates more jobs than needed | Coverage counts show it, and the filter can tighten per watch |
| Few sites yield matches | Effort goes into empty sites | Yield per site is reported, with a pause suggested after 60 days |
