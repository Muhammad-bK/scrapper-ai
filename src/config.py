"""Every setting of the service (SDD 16). No other module reads the environment."""

import os
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator

PROJECT_ROOT = Path(__file__).resolve().parent.parent

_BOOL_WORDS = {"true": True, "1": True, "yes": True, "false": False, "0": False, "no": False}


class Settings(BaseModel):
    # Repr hidden: a database address can hold a password.
    database_url: str = Field(default="postgresql:///job_scraper", repr=False)
    test_database_url: str = Field(default="postgresql:///postgres", repr=False)

    scraper_host: str = "127.0.0.1"
    scraper_port: int = 8100
    scraper_service_tokens: list[str] = Field(default_factory=list, repr=False)
    scraper_run_worker: bool = True
    scraper_workers: int = 2

    scraper_contact: str | None = None
    scraper_min_interval_seconds: float = 2.0
    scraper_daily_request_cap: int = 2000
    scraper_max_response_bytes: int = 5_000_000
    scraper_connect_timeout: int = 10
    scraper_read_timeout: int = 20
    scraper_max_redirects: int = 5

    scraper_size_limit: int = 300
    scraper_min_description_chars: int = 200
    scraper_max_description_chars: int = 50_000
    scraper_default_interval_seconds: int = 21600

    llm_provider: str = "gemini"
    llm_model: str = "gemini-3.5-flash-lite"
    llm_model_strong: str | None = None
    gemini_api_key: str | None = Field(default=None, repr=False)

    llm_price_input_usd_per_mtok: Decimal | None = None
    llm_price_output_usd_per_mtok: Decimal | None = None
    llm_strong_price_input_usd_per_mtok: Decimal | None = None
    llm_strong_price_output_usd_per_mtok: Decimal | None = None

    ai_cap_attempt_usd: Decimal = Decimal("0.50")
    ai_cap_site_month_usd: Decimal = Decimal("2.00")
    ai_cap_total_month_usd: Decimal = Decimal("10.00")
    ai_max_calls: int = 8
    ai_max_fetches: int = 15
    ai_max_seconds: int = 900
    ai_max_output_tokens: int = 4000

    @field_validator("scraper_service_tokens", mode="before")
    @classmethod
    def _split_tokens(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @field_validator("scraper_run_worker", mode="before")
    @classmethod
    def _read_bool(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        try:
            return _BOOL_WORDS[value.lower()]
        except KeyError:
            raise ValueError("SCRAPER_RUN_WORKER must be true, false, 1, 0, yes or no") from None


@lru_cache
def get_settings() -> Settings:
    load_dotenv(PROJECT_ROOT / ".env")
    values = {}
    for field in Settings.model_fields:
        value = os.environ.get(field.upper())
        if value:
            values[field] = value
    return Settings(**values)


def reset_settings_cache() -> None:
    get_settings.cache_clear()
