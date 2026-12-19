# T-610 · Operator runbook

| | |
| --- | --- |
| Milestone | 6 · Repair, status and deployment |
| Stage | R1 |
| Depends on | T-608, T-609 |
| Requirements | OPS-2, OPS-5 (and success measure M2: upkeep of at most 2 hours a month) |
| Design | SDD 13, 15, 19 |
| Size | Small |
| Network | No |

## Goal

Write down, in plain steps, how one person keeps the scraper running in about two hours a month.

## Files

- Create: `docs/RUNBOOK.md`
- Change: `README.md` (a link to it), `PROJECT_SPEC.md` (milestone 6 state and evidence)

## Build

`docs/RUNBOOK.md`, in short sections. Use numbered steps and the real commands. Try every command before writing it down.

| Section | Content |
| --- | --- |
| Start and stop | Start the service, stop it, and what happens to work in progress |
| Daily look (2 minutes) | Call `/v1/health/full`. What `ok`, `degraded` and `down` mean, and the first thing to check for each problem sentence |
| What each site state means | One line per state, and whether the operator must act |
| A site needs attention | Read the last run. A table from reason code to likely cause and first action. When to wait, when to start a repair, when to roll back, when to load a hand-written recipe |
| A site is blocked or disallowed | Do nothing technical. Tell the user. A block is never worked around |
| Add a site by hand | The operator commands, in order |
| Approve a sample | What to look at: titles, links, descriptions, the count, the problems list |
| Stop everything | The two switches, and how to resume |
| Change the service token | Add the new token as a second one, switch Job Engine, remove the old one |
| Change a cap or a limit | Which setting, and that a restart is needed |
| AI spending | Where to read it, what the three caps do, what "uncertain" calls are |
| After an engine change | Run `replay`, then the three verify scripts |
| Database | Where the data is, that migrations run at start, and that backups are part of the host's own plan |
| What to write in the upkeep log | The date, minutes spent, what was done. This feeds measure M2 |
| Never do | Point the service at Job Engine's database. Commit `.env` or recorded pages. Raise a cap to make a failing set-up pass. Use a proxy or a login to get past a block. Create or change cloud resources without the owner's decision |

Rules for the text: short sentences, no jargon without a one-line explanation, every command in a code block.

## Tests

- A second person, or a fresh agent session, follows three sections by reading only the runbook: "Add a site by hand", "A site needs attention" and "Stop everything". Each works as written against a local database and fixtures.

## Done when

- [ ] `docs/RUNBOOK.md` exists and every command in it was tried
- [ ] The README links to it
- [ ] The milestone ledger shows milestone 6 with its evidence
- [ ] No step in the runbook needs a cloud account

## Not in this ticket

- Any code change
- Hosting instructions for a specific provider
