# Running the scraper as a container

Where the scraper will be hosted is not decided, and nothing here needs a cloud service.

- `../Dockerfile`: the image, with the service and its locked dependencies.
- `../db/bootstrap.sql`: creates the scraper's own database login and database.
- `compose.scraper.yml`: one service with a 512 MB memory limit and no published port.

Steps, in order:

1. As the database administrator, run `db/bootstrap.sql` once, with a real password in place of `CHANGE_ME`.
2. In `compose.scraper.yml`, replace `CHANGE_ME_NETWORK` with the network that Job Engine's Compose project defines.
3. Set the environment on the host. At least `DATABASE_URL`, `SCRAPER_SERVICE_TOKENS` and `SCRAPER_CONTACT`; the AI settings only if AI set-up is wanted.
4. Start the container: `docker compose -f deploy/compose.scraper.yml up -d --build`.
5. From a container on the same network, call `GET http://job-scraper:8100/v1/health/full` with a service token.

To change the service token without refusing a valid call:

1. Set `SCRAPER_SERVICE_TOKENS` to both, `old,new`, and run step 4 again.
2. Move Job Engine to the new token.
3. Set `SCRAPER_SERVICE_TOKENS` to the new one only, and run step 4 again.

Each run of step 4 recreates the one container, so calls fail for the few seconds it takes to start.
