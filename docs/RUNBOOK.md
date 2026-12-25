# Operator runbook

This page is for the person who keeps the scraper running. It should take about two hours a month.

Words used here:

- **Site**: one company's careers page that the scraper watches.
- **Watch**: one owner's interest in one site.
- **Owner id**: a code word that Job Engine uses instead of a person's name. In release 1 the admins share one.
- **Recipe**: the saved description of how to read a site. Each change is a new **version**.
- **Run**: one reading of a site. The record of a run has an **outcome** and a **reason** code.
- **Collection**: a run that fetches jobs and saves them.

Where the scraper is hosted is the owner's decision. This page only assumes that you can run its container, or run it on your own computer.

## Before you start

All commands are typed in the folder of this repository. There are two set-ups. Use the one you have.

**A. The scraper runs on this computer.** Operator commands look like this:

```bash
uv run python -m src.cli --help
```

They work on the database named by `DATABASE_URL` (in the environment, else in `.env`). Check it is the scraper's own database before you change anything.

**B. The scraper runs in a container.** Put this in front of an operator command instead of `uv run`:

```bash
docker compose -f deploy/compose.scraper.yml exec job-scraper python -m src.cli --help
```

A recipe or criteria file must be copied into the container first. Then give the command the new path, for example `--file /tmp/my-recipe.yaml`.

```bash
docker compose -f deploy/compose.scraper.yml cp my-recipe.yaml job-scraper:/tmp/my-recipe.yaml
```

The container commands on this page were tried on 25 December 2026 against a local test container on a throwaway database: `up -d --build`, `ps`, `logs`, `exec`, `cp`, the `call` helper and `stop`. A name you do not set in the host's environment stays empty, and the service then uses its default.

### The `call` helper

Some things are only in the web interface. Paste this once in each new terminal.

```bash
CALL='
import os, sys, urllib.request, urllib.error
token = os.environ["SCRAPER_SERVICE_TOKENS"].split(",")[0].strip()
body = sys.argv[3].encode() if len(sys.argv) > 3 else None
request = urllib.request.Request("http://127.0.0.1:8100" + sys.argv[2], data=body, method=sys.argv[1],
    headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
try:
    with urllib.request.urlopen(request) as answer:
        print(answer.status, answer.read().decode())
except urllib.error.HTTPError as error:
    print(error.code, error.read().decode())
'
```

Then paste **one** of these two.

On this computer (this reads the token from `.env`):

```bash
export SCRAPER_SERVICE_TOKENS="$(grep '^SCRAPER_SERVICE_TOKENS=' .env | cut -d= -f2)"
call() { uv run python -c "$CALL" "$@"; }
```

In the container:

```bash
call() { docker compose -f deploy/compose.scraper.yml exec -T job-scraper python -c "$CALL" "$@"; }
```

`call` works only while the service is running (see [Start and stop](#start-and-stop)). Operator commands work without it.

Many commands and calls use `$OWNER`. Calls about a site need an owner id that watches that site. Set it once in each terminal:

```bash
OWNER=demo    # use the real owner id that Job Engine sends
```

## Start and stop

While the service runs, an operator command for a site may answer `error: this site is busy, try again in a minute`. Wait and run it again.

Start on this computer:

```bash
uv run uvicorn src.api:app --host 127.0.0.1 --port 8100
```

Stop it with `Ctrl-C` in that terminal.

Start, look, read the log, and stop the container:

```bash
docker compose -f deploy/compose.scraper.yml up -d --build
docker compose -f deploy/compose.scraper.yml ps
docker compose -f deploy/compose.scraper.yml logs --tail 100 job-scraper
docker compose -f deploy/compose.scraper.yml stop
```

The first time, follow [deploy/README.md](../deploy/README.md). The container restarts by itself after a crash, but not after you stop it.

What happens to work in progress when you stop:

1. Jobs already saved stay saved.
2. A task that was running may stay marked `running` for up to 30 minutes. Then it goes back in the queue. After three tries it is marked `failed`.
3. Until then, that site does no other work.
4. A repair or AI set-up that was cut off runs again. It may make paid AI calls again, within the same maximum cost.

To stop cleanly, use [Stop everything](#stop-everything) first, wait a minute, then stop the service.

## Daily look (2 minutes)

1. Check that the service answers. This needs no token.

```bash
curl http://127.0.0.1:8100/health
```

It prints `{"status":"ok","version":"0.1.0"}`. The container has no open port, so there use `call GET /health`.

2. Ask for the full health.

```bash
call GET /v1/health/full
```

| `status` | Meaning |
| --- | --- |
| `ok` | The database, the timer that starts collections (the **scheduler**) and the queue work |
| `degraded` | Something is late. Read the `problems` list |
| `down` | The database cannot be reached |

| Problem sentence | First thing to check |
| --- | --- |
| `The database cannot be reached.` | Is PostgreSQL running? Is `DATABASE_URL` right? |
| `The scheduler has never reported.` | Wait one minute after a start. If it stays, restart the service and read the log |
| `The scheduler has not reported for N minutes.` | Restart the service and read the log |
| `The oldest queued task has waited N minutes.` | One task may be stuck or very slow. Read the log. Restart the service |
| `1 site is overdue.` or `N sites are overdue.` | List the sites (below) and find the ones with `"overdue": true` |

3. Read the other numbers in the same answer.

- `sites_needing_attention` above 0: go to [A site needs attention](#a-site-needs-attention). This does **not** make the status `degraded`.
- `stop_all` is `true`: someone stopped all collection.
- `worker_enabled` is `false`: `SCRAPER_RUN_WORKER` is off, so nothing is collected by itself.

4. List the sites that the owner watches.

```bash
call GET "/v1/sites?owner_id=$OWNER"
```

## What each site state means

| `state` | Meaning | Do you act? |
| --- | --- | --- |
| `registered` | Added, but no working recipe yet. Read `state_reason` | Yes, if you want this site: see [Add a site by hand](#add-a-site-by-hand) |
| `setting_up` | An AI set-up is running | No |
| `awaiting_approval` | A sample waits for a yes or no. Nothing is collected | Yes: [Approve a sample](#approve-a-sample) |
| `active` | Collected on schedule | No |
| `needs_attention` | Three collections in a row failed. It is still tried once a day, with no AI. One good run makes it `active` again | Yes: [A site needs attention](#a-site-needs-attention) |
| `paused` | Every watch on it is paused | No |
| `unsupported` | The scraper cannot read this site. Read `state_reason` | Tell the user |
| `retired` | Nobody watches it any more | No |

A **failure streak** is the number of failed collections in a row (`consecutive_failures`). A failed collection has the outcome `total_failure` or `authentication_error`. Any other finished collection sets it back to 0. A skipped or stopped run does not change it.

Separately from the state, `"stopped": true` means the site's stop switch is on.

## A site needs attention

First set `OWNER` (see [Before you start](#before-you-start)).

1. Read the site and its last runs. Replace `1` with the site number (`site_id` in `call GET "/v1/sites?owner_id=$OWNER"`).

```bash
call GET "/v1/sites/1?owner_id=$OWNER"
call GET "/v1/sites/1/runs?owner_id=$OWNER&limit=5"
```

2. Take the `reason` of the newest run whose `kind` is `collect`.

| `reason` | Likely cause | First action |
| --- | --- | --- |
| `structure_changed` | The site was redesigned or moved (also a "page not found") | Open the page in your own browser. Then repair, or load a hand-written recipe |
| `validation_failed` | The job count does not fit, or a redirect or address was refused | Compare with the site. If many jobs really closed, wait. Otherwise repair |
| `timed_out` | The site or the network is slow | Wait a day |
| `site_error` | The site's own server fails | Wait a day |
| `rate_limited` | The site asks for fewer requests, or the daily request cap is used up | Wait until tomorrow. Never lower the pause between requests |
| `limit_reached` | The run hit a limit in the recipe (pages, requests, size or time) | Look at the site's size. A new recipe version can set other limits |
| `blocked` | The site refuses the scraper | [A site is blocked or disallowed](#a-site-is-blocked-or-disallowed) |
| `robots_disallowed` | The site's `robots.txt` (its rules for robots) says no, or could not be read | [A site is blocked or disallowed](#a-site-is-blocked-or-disallowed) |
| `unsupported` | The answer is not something the scraper can read | Look at the page. If it now needs a browser or a login, tell the user |
| `kill_switch` | A stop switch was on | Resume when you are ready |
| `none` | Nothing went wrong in that run, or there was no recipe to run | Nothing, or load a recipe |

3. Then choose.

**Wait** when the cause looks temporary (`timed_out`, `site_error`, `rate_limited`). To try again now:

```bash
uv run python -m src.cli collect --site 1
```

**Roll back** when the trouble started after you approved a new recipe version. List the versions. You can only go back to one in the state `superseded` (it was live before).

```bash
call GET "/v1/sites/1/recipes?owner_id=$OWNER"
```

If no version is `superseded`, there is nothing to roll back. Otherwise put its number in place of `1`:

```bash
uv run python -m src.cli rollback --site 1 --version 1 --owner "$OWNER"
```

**Repair** when the site changed. A repair tries a free method first, then the AI.

> **A repair can make PAID AI calls.** Start one only when the owner agreed to the cost. `--max-cost` is the most it may spend, in USD. It cannot be above `AI_CAP_ATTEMPT_USD`. It needs `SCRAPER_CONTACT`, and for the AI step a key and the model prices.

```bash
call GET "/v1/sites/1/setup?owner_id=$OWNER"
uv run python -m src.cli repair --site 1 --owner "$OWNER" --max-cost 0.20 --hint "the job list moved"
```

Run the first line alone and read it. It shows the cap, what is left this month, and whether a repair can start. If `can_start` is `false`, do not run the second line: fix what `reason` says first. The old recipe stays live until you [approve the new sample](#approve-a-sample).

The repair prints an attempt number and `succeeded`, `failed` or `stopped_at_cap` (a limit was reached). If there is no new version, read why: see `report` in the answer, above all `stopped_because`. Replace the last `1` with the attempt number.

```bash
call GET "/v1/sites/1/attempts/1?owner_id=$OWNER"
```

**Write the recipe by hand** when you cannot or do not want to pay for AI, or the repair failed. See [recipes/README.md](../recipes/README.md), then do steps 3 to 6 of [Add a site by hand](#add-a-site-by-hand). The site keeps its state until you approve.

## A site is blocked or disallowed

1. Do nothing technical. A block is never worked around.
2. Stop the site, so the scraper does not keep asking.

```bash
uv run python -m src.cli stop --site 1
```

3. Tell the user that this site cannot be watched.

If `robots.txt` only failed to load (the site's server was down), wait a day and then run `resume`.

## Add a site by hand

First set `OWNER` (see [Before you start](#before-you-start)). `SCRAPER_CONTACT` (in `.env` or the environment) must hold a real contact address or URL. Without it, `sample` and `collect` read nothing. The commands below use site `1`, watch `1` and version `1`: use the numbers that the commands print.

1. Add the site. Use `--host name` as well if the jobs live on a second host name.

```bash
uv run python -m src.cli add-site --url https://careers.example.org/jobs --name "Example"
```

2. Add the watch. Without `--criteria`, the watch receives every job.

```bash
uv run python -m src.cli add-watch --site 1 --owner "$OWNER"
```

3. Write the recipe. Start from [recipes/example.yaml](../recipes/example.yaml) and read [recipes/README.md](../recipes/README.md). Check the file:

```bash
uv run python -m src.recipe_io my-recipe.yaml
```

The last line must be `OK`. A `RuntimeWarning` above it can be ignored.

4. Load it. It becomes a proposed version.

```bash
uv run python -m src.cli load-recipe --site 1 --file my-recipe.yaml
```

5. Try it on a small part of the site. This fetches live pages.

```bash
uv run python -m src.cli sample --site 1 --version 1
```

6. Look at the sample and approve it, as in [Approve a sample](#approve-a-sample).

7. Collect once and look at the result.

```bash
uv run python -m src.cli collect --site 1
uv run python -m src.cli pull --watch 1 --owner "$OWNER"
```

After this, the running service collects the site by itself, every 6 hours unless a watch asks for another interval.

## Approve a sample

1. Print the stored sample.

```bash
uv run python -m src.cli show-sample --site 1 --version 1
```

2. Compare it with the careers page in your browser.

| Look at | It is good when |
| --- | --- |
| Titles (`jobs`) | They are real job titles, not menu words |
| Links (`url`) | Each opens the right job |
| Descriptions | They are the job's full text, not a teaser or a cookie notice |
| Count (`jobs_on_first_page`, `site_count`) | They match what the site shows |
| Problems (`problems`) | The list is empty |
| Dropped (`dropped`) | It is 0 |

3. Say yes or no.

```bash
uv run python -m src.cli approve --site 1 --version 1 --owner "$OWNER"
uv run python -m src.cli reject --site 1 --version 1 --owner "$OWNER"
```

A recipe that failed its checks cannot be approved.

## Stop everything

There are two switches. A running collection stops at its next page.

| Switch | Stop | Resume |
| --- | --- | --- |
| One site | `stop --site 1` | `resume --site 1` |
| All sites | `stop-all` | `resume-all` |

```bash
uv run python -m src.cli stop --site 1
uv run python -m src.cli resume --site 1
uv run python -m src.cli stop-all
uv run python -m src.cli resume-all
```

The same through the web interface:

```bash
call POST /v1/sites/1/stop "{\"owner_id\": \"$OWNER\"}"
call POST /v1/sites/1/resume "{\"owner_id\": \"$OWNER\"}"
call POST /v1/stop-all
call POST /v1/resume-all
```

To check, look for `stop_all` in the full health answer (all sites), and `stopped` in the site answer (that site's own switch only; `stop-all` does not change it).

`resume-all` does not lift a single site's own switch. The switches stop page reading. They are not a switch for AI spending: a repair that is already running may still call the AI, up to its maximum cost.

## Remove an owner

Use this when a user leaves. It deletes all of that owner's watches and criteria and cannot be undone. A site that nobody else watches becomes `retired`. Put the owner id in place of `THE_OWNER_ID`.

```bash
call DELETE /v1/owners/THE_OWNER_ID
```

It answers with four counts. There is no operator command for this.

## Change the service token

The service accepts two tokens at once, so no call is refused.

1. Make a new token.

```bash
python3 -c 'import secrets; print(secrets.token_hex(32))'
```

2. Set `SCRAPER_SERVICE_TOKENS` to `old,new` (in `.env`, or in the host's environment). Restart the service. For the container, run:

```bash
docker compose -f deploy/compose.scraper.yml up -d --build
```

3. Move Job Engine to the new token.
4. Set `SCRAPER_SERVICE_TOKENS` to the new token only. Restart again as in step 2.

Each restart makes calls fail for a few seconds. In a terminal where you pasted the `call` helper, paste the set-up again afterwards.

## Change a cap or a limit

Settings are read when the service starts, so **restart after every change**. All names and defaults are in [.env.example](../.env.example).

| Setting | Default | What it limits |
| --- | --- | --- |
| `SCRAPER_DAILY_REQUEST_CAP` | 2000 | Requests per site per day |
| `SCRAPER_MIN_INTERVAL_SECONDS` | 2.0 | Pause between requests to a site. Do not lower it |
| `SCRAPER_MAX_RESPONSE_BYTES` | 5000000 | Size of one page |
| `SCRAPER_SIZE_LIMIT` | 300 | Above this many jobs, only jobs whose title a watch could match are opened |
| `SCRAPER_DEFAULT_INTERVAL_SECONDS` | 21600 | Time between collections (6 hours). It stays between 1 hour and 7 days |
| `SCRAPER_WORKERS` | 2 | Tasks run at the same time (1 to 4) |
| `AI_CAP_ATTEMPT_USD` | 0.50 | One AI set-up or repair |
| `AI_CAP_SITE_MONTH_USD` | 2.00 | One site in a month |
| `AI_CAP_TOTAL_MONTH_USD` | 10.00 | The whole service in a month |

Do not raise a cap to make a failing set-up pass. A recipe's own limits are inside the recipe: load a new version to change them.

## AI spending

AI is used only for set-up and repair that someone asked for. Collection on a schedule never uses it.

```bash
call GET "/v1/costs?owner_id=$OWNER"
call GET "/v1/costs?owner_id=$OWNER&month=2026-12"
```

It shows the month's total for the service, the three caps, and the cost of each site this owner watches. Months are counted in UTC.

Before each AI call, the scraper sets aside the highest cost it could have. A call that would break any of the three caps is refused. So is every call when the model's price is not set.

An **uncertain** call is one where the scraper cannot know if the provider charged for it, for example after a time-out. It counts at the full amount set aside. Compare with the provider's own bill if the numbers surprise you.

## Old data

A clean-up (**retention**) runs once a day by itself, while the service runs with its worker on. You do nothing.

| Data | Kept |
| --- | --- |
| Text of a closed job | Removed after 90 days |
| The rest of a closed job's row | Deleted after 12 months |
| Run records | Deleted after 12 months |
| Finished tasks | Deleted after 30 days |

## Memory

The container may use at most 512 MB (`mem_limit` in `deploy/compose.scraper.yml`). One test run over 2,000 invented jobs peaked at 120.7 MB. It has not been measured on Linux, with two workers at once, or on real sites. See [the numbers](evidence/R1-memory.md).

If the container keeps restarting, read its log and watch its memory:

```bash
docker compose -f deploy/compose.scraper.yml logs --tail 100 job-scraper
docker stats --no-stream
```

## After an engine change

The **engine** is the code that reads pages. After any change to it:

```bash
uv run python -m src.cli replay
uv run python verify_s1.py
uv run python verify_s2.py
uv run python verify_r1.py
```

`replay` reads the saved pages of every live recipe again, with no network. `DIFFERS` means the change broke that site: do not release it. `replay` must run with the new code against the database that holds your sites. The three checks use a throwaway database on the server named by `TEST_DATABASE_URL`, and use no network and no paid AI.

## Database

- The scraper has its own database and login. It is never Job Engine's database.
- [db/bootstrap.sql](../db/bootstrap.sql) creates them once.
- Schema changes (**migrations**) run by themselves when the service starts. Operator commands run them too.
- To see which have run:

```bash
uv run python -m src.migrate --status
```

- Backups are part of the host's own plan. The scraper makes none.

## Upkeep log

After each session, write one line in your own log: the date, the minutes spent, and what was done. The target is at most 120 minutes a month (measure M2).

| Date | Minutes | What was done |
| --- | --- | --- |
| 2026-12-25 | 10 | Daily look. One site slow, waited |

## Never do

- Never point the service at Job Engine's database.
- Never commit `.env`, a token, or pages saved from real sites.
- Never raise a cap to make a failing set-up pass.
- Never use a proxy or a login to get past a block.
- Never create or change cloud resources without the owner's decision.
