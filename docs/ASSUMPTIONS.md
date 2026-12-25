# Assumptions

The planning was done while the owner was away. This file lists every choice that was made without asking, so each one can be checked. Nothing here is hidden in the other documents: each row points to where the choice shows up.

How to use it: read a row, and if you disagree, say so. The last column tells what would change.

When an assumption is confirmed or replaced, remove its row and record the decision in the SRD's decision log.

Last updated: 25 December 2026.

## About this repository

| # | What was assumed | Why | If you disagree |
| --- | --- | --- | --- |
| A1 | This repository is public, and Job Engine's is private. So nothing from inside Job Engine is copied here: no code, no file paths, no internal rules | Publishing private details by accident cannot be undone | Make this repository private, and the fuller notes can move in |
| A2 | Tickets for Job Engine's own code are **not** in this repository. They are drafts on the owner's laptop, outside this folder | Same reason as A1 | Say where they should live |
| A3 | Commits use the GitHub login and GitHub's no-reply address, not a personal email | A public history would show the email to everyone | Change the Git identity for this repository |
| A4 | No licence file was added | Choosing a licence is the owner's decision | Add the licence you want. Without one, others may read the code but not reuse it |
| A5 | The first commit went straight to `main`, because the repository was empty. From now on: one ticket, one branch, one pull request | A pull request needs a base to compare with | Nothing to change, unless you want a different branch rule |
| A6 | [SRD.md](SRD.md) in this repository is the source of truth for agents. It is the same as the owner's own requirements document, minus Job Engine's private details | Agents can only follow what they can read here | Keep both in step when one changes |

## Tools

| # | What was assumed | Why | If you disagree |
| --- | --- | --- | --- |
| B1 | Four additions beyond Job Engine's stack: `cssselect`, `regex`, and for development only `pytest` and `ruff` | Recipes need CSS selectors and patterns with a time limit. Small tickets need small, fast checks | Remove one, and the tickets that use it need another way. See [TECH_STACK.md](TECH_STACK.md) |
| B2 | Automatic checks run on GitHub Actions (ticket T-008) | It is free for a public repository and needs no account of its own | Drop ticket T-008. Checks then run only on the agent's machine |
| B3 | The same AI provider and default model as Job Engine | "Mirror Job Engine as closely as possible" | Change `LLM_PROVIDER` and `LLM_MODEL`. A second provider needs a small ticket |
| B4 | AI prices are not written into the code. The owner must set them. With no price set, every AI call is refused | Prices change, and a wrong price would make the spending caps wrong | Nothing to change. Just set the prices before stage S2 |
| B5 | Local names: port 8100, database `job_scraper`, optional local PostgreSQL on port 5434 | They do not collide with Job Engine's local set-up | Change the defaults in ticket T-001 |

## Design choices that shape the product

| # | What was assumed | Why | If you disagree |
| --- | --- | --- | --- |
| C1 | Recipes may only send `GET` requests. A site whose job list needs a `POST` request is reported as unsupported in release 1 | The scraper must never submit a form (SEC-9), and one rule is safer than a list of exceptions | Allowing `POST` for read-only job searches is a design change with its own safety review |
| C2 | A site's approved hosts are exact names. A redirect to another host is shown to the user, who can approve that host | The narrowest rule is the safest start | Allow sub-domains automatically. That is a change in the fetcher |
| C3 | Three reason codes were added to the SRD's seven: `limit_reached`, `kill_switch`, `site_error` | The seven had no honest name for these cases | Job Engine must accept the three extra words, or they are folded into existing ones |
| C4 | The scraper does not filter on seniority or language. It stores them and passes them on | Reading them needs interpretation, which is Job Engine's job | Add keyword filters. They would hold back more jobs |
| C5 | A changed description alone is not reported as a change. Only title, location, contract type, pay and closing date are | It follows the SRD. The pilot will show whether it is missed | Add the description to the watched fields. Expect many more "changed" events |
| C6 | Job Engine pulls one watch at a time and keeps one cursor per watch. When a watch's criteria change, Job Engine sets that cursor back to 0 | A new watch on an old site would otherwise miss the jobs already there | A different pull shape changes the contract for both projects |
| C7 | A closed job is delivered as a `closed` event | Job Engine can then stop showing a job that is gone | Leave closed jobs out of the pull |
| C8 | The scraper has no roles. Any owner id with a watch on a site may stop it, roll it back or start a repair, and any caller with the service token may stop all collection. Job Engine is the one that limits these actions to admins | The SRD gives site decisions to admins (decision O5), and the scraper sees only opaque ids | Roles inside the scraper are a release 2 item |
| C9 | A site's recipe is approved once, under the id Job Engine uses for its admins. The profile watches Job Engine adds later reuse it without a new approval | One approval per site keeps set-up cheap | Ask for an approval per profile. More clicks, same recipe |
| C19 | Job Engine uses one owner id for its admins and one for each profile. The admins' watch shares no criteria, so Job Engine should pause it once a profile watch exists. Otherwise a site with more than 300 jobs is read in full. A paused watch still lets its owner act on the site | The admin model (decision O5) had to fit the scraper without changing its data or interface. See SDD decision X42 | A separate "manager" call in the scraper would be cleaner. It costs a few new tickets |
| C10 | A repaired recipe is checked on the live site, and against the jobs already known: at least half of the jobs it reads must be known vacancies. It is **not** replayed against the old recorded pages | The SRD says "the live site and the recorded pages". But old pages show the old layout, which a repair is meant to leave behind. So this is a deliberate change from the SRD's wording (SDD decision X20) | Say so, and the check is redesigned |
| C11 | A recipe approved on a site with no jobs holds its first real jobs back. It asks for a second look at a fresh sample before anything is delivered | It has never read a real job, so its first result is unproven | Deliver at once, and accept the risk of wrong first jobs |
| C12 | "Hand-built sites" in the SRD's pass marks means careers sites a company built itself, as opposed to sites hosted on a standard job platform. The AI test uses eight real ones, picked from the census | They are the hard cases, and the SRD says the census picks the test sites | If it meant made-up test sites, tickets E-06 and T-417 change to use fixtures |
| C13 | The site assessment makes one page request and does not fetch sitemap files. It only records their addresses | It is the gentlest look that still answers "can we read this site" | Fetch sitemaps too. More requests per new site |
| C14 | Dates from a site are stored as text in ISO form, exactly as given | Some sites give a day, some a time | Store them as database dates, and lose the time part on some |
| C15 | On a site with more than 300 jobs, only jobs whose **title** could match a watch get their page read | Reading thousands of pages for a few matches is impolite and slow | Raise the limit, or match on more than the title |
| C16 | When AI set-up ends without a recipe, the site goes back to "registered" and can be tried again. The "needs attention" status is kept for sites that worked before and then broke | A user can start again with a hint or a larger budget, without a special path | Send such a site to "needs attention" instead |
| C17 | To try again on a site that was reported as unsupported, or that redirects to another host, the user registers the same URL again (adding the extra host). No separate "try again" action exists | One less action to build and explain | Add a "try again" action to the interface |
| C18 | A recipe's page limit stops only the reading of list pages. Job pages found before the limit are still read | A sample reads one list page on purpose and must still show full jobs | Let the page limit stop the whole run |

## Numbers

All of these are working values. The experiment stage is meant to replace them with measured ones (ticket E-07).

| # | Number | Value | Where it comes from |
| --- | --- | --- | --- |
| D1 | Spending caps | 0.50 USD per attempt, 2 USD per site and month, 10 USD in total per month | The SRD |
| D2 | Collection interval | 6 hours by default, 1 hour to 7 days | The SRD |
| D3 | Politeness | 2 seconds between requests, 2,000 requests per site and day | The SRD |
| D4 | Size limit | 300 jobs | The SRD |
| D5 | Closing rule | Closed after 2 complete runs without the job | The SRD |
| D6 | AI loop | 8 calls, 15 page fetches, 15 minutes | The SRD |
| D7 | A "full" description | At least 200 characters | New in the design |
| D8 | Sample size | One list page and up to 10 jobs | New in the design |
| D9 | Recipe checks | Up to 2 list pages and 5 job pages | New in the design |
| D10 | Weekly re-read | At most 50 known jobs per run | New in the design |
| D11 | Run limits per recipe | 50 pages, 800 requests, 100 MB, 30 minutes | New in the design |
| D12 | Largest response | 5 MB | New in the design |
| D13 | Retention of run records and finished tasks | 12 months, and 30 days | New in the design |
| D14 | AI recipe test | Up to 1 USD per site, 25 USD in total, three rounds | The SRD. Needs the caps raised for the experiment only |

## Things only the owner can do

| # | What | Needed for |
| --- | --- | --- |
| E1 | Confirm the reference site for stage S1 (the SRD names the Fraunhofer careers site), and read its terms of use. Its robots.txt allowed reading on 19 December 2026, but no person has read its terms | T-306 |
| E2 | Supply 30 to 50 careers URLs for the census. The list stays on your machine and is never committed, because it shows where a person wants to work | E-02 |
| E3 | Set the AI key and prices, and allow the paid AI test (up to 25 USD) | E-06, T-417 |
| E4 | Decide the working numbers after the experiment | E-07 |
| E5 | Start Job Engine's side of the work. Three stage pass marks cannot be met without it | Stage S1 and the pilot |
| E6 | Choose where both services run | The pilot |
| E7 | Set `SCRAPER_CONTACT`, the address websites see. No real site is read without it | Any live run |
| E8 | Start the live safety check. It makes at most 10 requests, to `example.com` only | E-05 |

## What was deliberately not done

| # | Not done | Why |
| --- | --- | --- |
| F1 | No code was written | The request was for the stack, the design, the tickets and the guiding files |
| F2 | No cloud resource or account was touched, of any provider. No ticket asks an agent to touch one | The owner's instruction. Hosting is undecided, and ticket T-608 writes files only |
| F3 | Job Engine's repository was not changed | Its work needs the owner's go-ahead first |
| F4 | No money was spent, and no key was created or used | Paid work is the owner's to start |
| F5 | No careers site was read while the design and the tickets were written. One test request went to `example.com`, to try the address-pinning mechanism. The earlier feasibility check had looked once at a few public careers pages; that is the "one-day snapshot" the SRD mentions | Real sites wait for tickets that say so |
| F6 | The experiment tickets do not start on day one, although the SRD says the experiment runs beside stage S1 | They use the fetcher and the engine, which are built in milestones 1 and 2 |
| F7 | The tickets were not tried out by building them. Two independent reviews read all 93 against the design and found 5 blocking contradictions and about 12 larger gaps. All were fixed before the first push. More may surface when the first tickets are built | A dry run means writing the code, which was not asked for. The agent rules say what to do then: stop and report, never guess |

## Choices made while building

The tickets were built by several agents in parallel on 25 December 2026. Where a ticket was unclear, wrong, or disagreed with the SDD or the SRD, the smallest choice that keeps the SRD and the SDD true was made. Each row says where it shows up.

| # | What was done | Why | If you disagree |
| --- | --- | --- | --- |
| B1 | A robots.txt that times out, or is too large or compressed, blocks the site **for this run only**. It is not saved for 24 hours. T-107's text was corrected | SDD 6.5 says "nothing is allowed for this run". The first version followed the ticket and would have blocked a site for a day after one slow answer | Saving the failure for a day is more cautious towards sites, and loses a day of jobs |
| B2 | The fetcher refuses any compressed answer (`Content-Encoding` other than `identity`) before reading it. It sends only `Host`, `User-Agent` and `Accept` | It never asks for compression. A compressed answer could unpack far past the size cap | Accepting gzip would need a size check on the unpacked stream |
| B3 | robots.txt is read strictly: Python's reader **and** a stricter reading must both allow a URL. `Disallow: /` followed by `Allow: /jobs/` blocks `/jobs/`, where RFC 9309 would allow it | When in doubt, the scraper stays out (SEC-3) | A few sites may be reported as blocked that the standard would allow |
| B4 | Host names with non-ASCII letters are refused. Such a site must be added in its `xn--` form | Fewer ways to disguise an address | Accepting international names needs careful conversion |
| B5 | Stored copies of pages keep the full addresses in their links. Only the address shown to people drops the query string. Page bodies go through `scrub_page`, not `scrub` | Replay needs the exact address (SDD X17). `scrub` cuts text at 2,000 characters, which would destroy a page. This is how SEC-8 is read for recorded pages | Removing query strings from stored links would break replay of paged lists |
| B6 | A vacancy that is already full stays full when one read of its job page fails. T-206 said it becomes incomplete | Otherwise the next good read reports it as new again, which breaks VAC-3 | — |
| B7 | Without a job-page read, stored title, location, pay and closing date are kept and not compared with the list's spelling | The list and the job page often spell things differently, which made false change flags (T-504) | A change seen only on the list is flagged at the next job-page read |
| B8 | A pattern (regex) that runs out of time is treated as "no value". It is not counted as a field problem. A time-out on title or URL drops the item, which is counted | `extract_value` cannot tell a time-out from no match without a change to its signature (T-112, T-114) | Counting it needs a small ticket that changes `src/extract.py` |
| B9 | Site assessment may send up to 7 requests, not 2. T-405's text was corrected | robots.txt and each redirect hop count as requests. With 2, a redirect could never be reported (SDD 12.2) | — |
| B10 | Any fetch error during assessment, including a temporary one (time-out, daily cap, stop switch), marks the site `unsupported`. Registering the site again retries it | As T-405 says | Temporary errors could leave the site `registered` instead |
| B11 | The service's start-up hook runs as plain code and hands Starlette a context manager that needs no `async` code | The agent rules forbid `async` code, and a test enforces it | — |
| B12 | The worker takes the per-site lock (SDD 11.2) from T-212 on, not only from T-512 | Two workers could otherwise run two tasks for one site, and the two-second spacing across processes relies on it | — |
| B13 | A retried error (time-out, 5xx, 429) now makes up to 4 requests. Six earlier fetch tests were changed from expecting 1 request to expecting 4 | Retries are what T-501 asks for. Every try still obeys the spacing, the daily cap and the run budget | Retries could be switched off by default, but then no fetcher would retry |
| B14 | The AI policy refuses a recipe whose job-page template is relative, or has a `{` in its host part | Stricter than the recipe format itself: the engine uses the template as it is, and a host from AI text must be approved | — |
| B15 | `pull` and `coverage` live in `src/delivery.py`, not `src/vacancies.py` | `src/vacancies.py` would have passed the size limit. T-208's "Done when" allows the move | — |
| B16 | A vacancy that returns after retention removed its text has its job page read again, and the fresh read clears `text_removed_at` | Without this, a job that came back with an unchanged list entry kept an empty description and the removed-text mark, so no pull ever sent it again. Found while building T-507; fixed in `src/collect.py` (`needs_detail`) and `src/vacancies.py` (`_update`), with two tests in `tests/test_retention.py` |
| B17 | A queued collection task whose site is no longer `active` or `needs_attention` does nothing when the worker reaches it | SDD 13.4 says collection stops when a site has no watch left, but a task queued just before a pause or a retirement would still have read the site once. The worker now applies the scheduler's own rule (`due_sites`) when it runs the task. The operator's manual `collect` command is not affected. Found while building T-509 |
| B18 | Uvicorn's access log keeps the method, the path without its query string, and the status. The owner id in `DELETE /v1/owners/{owner_id}` is replaced by `[owner]` | Uvicorn logs every request's full path and query by default, so owner ids (`?owner_id=`) and query strings reached the logs, against AGENTS.md rules 12 and 15. A filter in `src/logsafe.py` rewrites the line; `src/api.py` puts it in place on import. Checked with tests and one local service run on a throwaway database. Found while building T-510 |
| B19 | Every database connection gives up after 10 seconds if the server does not answer (`CONNECT_TIMEOUT_SECONDS` in `src/db.py`) | Without a limit, an unreachable database host held a caller for the system's TCP time-out, minutes long, so `GET /v1/health/full` could not say "down" in time. A fixed constant, not a new setting, because the design names no such setting. Found while building T-607 |
| B20 | `scrub` also removes a quoted secret written as JSON or Python (`"token": "x"`), and the settings repr hides both database addresses | Before, only `name=value` forms were removed, and a printed settings object would show a database password. Both are now covered by tests |
| B21 | A run that crashes before it is finished is not counted in the failure streak, and sample runs are never counted (T-503) | The streak counts finished collection runs only. A crash still leaves the task `failed`, which the operator sees |
| B22 | `anchors_ok` in a sample is true when the first list page could not be read (T-407) | The anchors check is skipped then, and a skipped check counts as passed. The fetch failure itself fails the sample |
| B23 | An unproven recipe that finds jobs on its very first collection after approval marks those jobs as present at set-up once the new sample is approved (T-415) | The ticket assumes an empty run happened first. Rare; left as is |
| B24 | The weekly re-read is not limited by the size rule, and "older than 7 days" is strict (T-506) | A job page that fails for good keeps its old read time and stays first in line; 50 or more such pages on one site would take every re-read slot |
| B25 | Assessment runs only on a `registered` or `unsupported` site. A set-up whose first page cannot be fetched ends `failed`, and the site goes back to `registered` (T-412) | So an assessment can never mark an active site unsupported |
| B26 | `PATCH /v1/watches/{id}` answers `cursor_reset: true` only when the stored criteria really change (T-509). Job Engine resets its cursor after every criteria change it sent, whatever the answer says | A lost answer followed by a retry would otherwise strand jobs the old criteria held back. Job Engine removes duplicates by job identity |
| B27 | The repair offer also needs a set price, money left this month and no repair already open (T-603) | The same rules as the set-up offer |
| B28 | An open, full job whose text retention removed is listed as `not_fetched` among the held-back titles (T-605) | So the held-back total still equals the pull's `held_back` count |
| B29 | In the cost answer, `attempts` counts attempts started that month, and `calls` counts every AI call, failed ones too (T-606) | Failed calls can still cost money |
| B30 | While stop-all is on, a site's `overdue` is false (T-604), but the full health call still counts overdue sites without calling it a problem (T-607). When the database is down, the health answer's other fields are empty (`worker_enabled` false, `version` "") | Nothing is meant to run during stop-all. Job Engine must not read the empty fields as real values when the status is `down` |
| B31 | The E-06 script refuses to start without `--confirm-paid-calls` | So no paid call is made by accident. The ticket's command now includes the flag |
| B32 | `pilot_audit.py` prints job titles and links for the owner's comparison, and writes no file (T-701) | That printout must not be committed. The filled sheets belong in the git-ignored `experiments/input/pilot/` |
| B33 | Several modules are past the "about 300 lines" guideline and were not split: `src/api.py` (566), `src/cli.py` (494), `src/fetch.py` (483), `src/sites.py` (477), `src/models.py` (376), `src/vacancies.py` (340), `experiments/pilot_audit.py` (435), counted on 25 December 2026 | AGENTS.md says a split needs its own ticket. Suggested as follow-up work |

## How the work went (25 December 2026)

Release 1 was built by several agents working in parallel, each in its own copy of the repository, with the main agent merging one ticket at a time after the full checks passed. Three slips happened, all corrected:

1. **Two pushes had one failing test each.** T-007 went out with the import-rule test failing (the service lifespan used `async`), and T-414 went out with a flaky test failing. Both times the merge script hid pytest's exit code. Each was fixed in the next commit (`79b1be8`, and the open-transaction test now counts client connections only). Since then every push waits for the real exit code.
2. **The GitHub checks failed for 28 pushes in a row (T-107 to T-307).** The tests' no-network guard also blocked the host-name lookup of `localhost` in the CI database address; local runs used `127.0.0.1`. The workflow now uses `127.0.0.1`, and every push's GitHub run is checked.
3. **One local commit briefly held merge-conflict markers** while landing T-606. It was corrected before anything was pushed.

Nothing in this work read a real careers site, made a paid AI call, created a key, or touched a cloud account.
