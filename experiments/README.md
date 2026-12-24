# Experiments

Scripts for the S0 experiment. They are not part of the service. `input/` and `output/` are git-ignored,
because they show where a person wants to work. Never commit a list, a result file or a host name.

## Site census (E-02)

It asks each site on your list for one page (the fetcher also reads robots.txt and follows allowed
redirects), with no AI. Only the owner starts it.

1. Make a database whose name ends in `_exp` and apply the migrations:

   ```sh
   createdb job_scraper_exp
   DATABASE_URL=postgresql:///job_scraper_exp uv run python -m src.migrate
   ```

2. Put the careers URLs in `experiments/input/sites.txt`, one per line, with `https://`. Lines that start
   with `#` are ignored.
3. Set `SCRAPER_CONTACT`, then run:

   ```sh
   DATABASE_URL=postgresql:///job_scraper_exp uv run python -m experiments.census \
     --input experiments/input/sites.txt --out experiments/output/census.csv
   ```

4. To print the numbers again without any request:

   ```sh
   uv run python -m experiments.census --summary-only --out experiments/output/census.csv
   ```

A site already assessed in this database is not asked again; its row comes from the stored answer. To
look at every site afresh, use a new `_exp` database.

## After the run

Write `docs/evidence/S0-census.md` with numbers only, taken from the printed summary: sites looked at,
supported, unsupported by reason, with structured job data (those plain analysis could probably solve),
per platform, and custom-built. Pick eight custom-built sites for the AI recipe test and name them A to H.
Only the letters are committed; keep the key from letter to site in `experiments/output/`.
