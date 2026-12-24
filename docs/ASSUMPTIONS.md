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
