# R1 evidence: memory of one large collection (REL-4)

Numbers only (rule 18). Measured on 2026-12-25 with a fixture site built in memory: no website was
requested and no AI was called.

```text
TEST_DATABASE_URL=postgresql://jobscraper:jobscraper@127.0.0.1:5434/postgres \
    uv run python -m experiments.memory_check
```

| Item | Value |
| --- | --- |
| Invented jobs on the site | 2,000 |
| Jobs seen and stored | 2,000 |
| List pages read | 11 |
| Job pages read in full (the run stops at 2,000 requests) | 1,989 |
| Bytes of pages read | 8,102,056 |
| Runs measured | 4 |
| Highest peak memory of the four runs | 120.7 MB |
| Other three peaks | 105.5, 106.5, 106.0 MB |
| Limit of the check | 400 MB |
| Limit of the container | 512 MB |

1 MB is 1,000,000 bytes. The peak is `ru_maxrss` of the whole process, which also holds the fixture
pages and the loaded web service.

## What this does not measure

| Item | Status |
| --- | --- |
| The same check on Linux, inside the container | not run yet |
| Two worker threads collecting two large sites at once | not run yet |
| Real sites, whose pages are far larger than the fixture pages | not run yet |
