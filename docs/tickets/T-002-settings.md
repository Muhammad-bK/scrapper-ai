# T-002 · Settings

| | |
| --- | --- |
| Milestone | 0 · Foundation |
| Stage | S1 |
| Depends on | T-001 |
| Requirements | CST-1 (the cap values live here) |
| Design | SDD 16 |
| Size | Small |
| Network | No |

## Goal

Read every setting from the environment into one typed object, so no other module reads `os.environ`.

## Files

- Create: `src/config.py`, `tests/test_config.py`

## Build

1. `PROJECT_ROOT = Path(__file__).resolve().parent.parent`.
2. `class Settings(BaseModel)` with one field per row of the table in SDD 16. The field name is the setting name in lower case, for example `SCRAPER_PORT` becomes `scraper_port`.
   - Types: `int` for counts, sizes, ports and whole seconds. `float` for `scraper_min_interval_seconds`. `bool` for `scraper_run_worker`. `Decimal` for the three `ai_cap_*` fields. `Decimal | None` for the four price fields. `str | None` for `scraper_contact`, `llm_model_strong` and `gemini_api_key`.
   - `scraper_service_tokens: list[str]`. The environment value is split on commas, each part is stripped, and empty parts are dropped.
   - Defaults are exactly the ones in SDD 16.
3. `def get_settings() -> Settings`: calls `load_dotenv(PROJECT_ROOT / ".env")`, builds `Settings` from `os.environ`, and caches the result with `functools.lru_cache`.
4. `def reset_settings_cache() -> None`: clears that cache. Tests use it.
5. A `bool` setting accepts `true`, `false`, `1`, `0`, `yes`, `no` in any case. Anything else raises `ValueError` naming the setting.
6. An empty string in the environment counts as "not set".

## Tests

- With no environment variables, every default matches SDD 16.
- `SCRAPER_SERVICE_TOKENS=" a , b ,"` gives `["a", "b"]`.
- `SCRAPER_RUN_WORKER=No` gives `False`. `SCRAPER_RUN_WORKER=maybe` raises `ValueError`.
- `AI_CAP_ATTEMPT_USD=0.25` gives `Decimal("0.25")`.
- A price that is not set is `None`.
- `get_settings()` returns the same object twice, and a new one after `reset_settings_cache()`.

Use `monkeypatch.setenv` and `monkeypatch.delenv`. Call `reset_settings_cache()` at the start of each test.

## Done when

- [ ] `uv run pytest tests/test_config.py` passes
- [ ] `uv run ruff check src tests` reports no problems
- [ ] No setting is read anywhere else in `src/`

## Not in this ticket

- Checking that required settings are present. Each caller does that when it needs one
- Reading settings from the database
