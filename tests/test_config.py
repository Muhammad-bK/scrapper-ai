from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest

from src import config
from src.config import Settings, get_settings, reset_settings_cache

# SDD 16, written out again so a changed default is noticed.
DEFAULTS = {
    "database_url": "postgresql:///job_scraper",
    "test_database_url": "postgresql:///postgres",
    "scraper_host": "127.0.0.1",
    "scraper_port": 8100,
    "scraper_service_tokens": [],
    "scraper_run_worker": True,
    "scraper_workers": 2,
    "scraper_contact": None,
    "scraper_min_interval_seconds": 2.0,
    "scraper_daily_request_cap": 2000,
    "scraper_max_response_bytes": 5_000_000,
    "scraper_connect_timeout": 10,
    "scraper_read_timeout": 20,
    "scraper_max_redirects": 5,
    "scraper_size_limit": 300,
    "scraper_min_description_chars": 200,
    "scraper_max_description_chars": 50_000,
    "scraper_default_interval_seconds": 21600,
    "llm_provider": "gemini",
    "llm_model": "gemini-3.5-flash-lite",
    "llm_model_strong": None,
    "gemini_api_key": None,
    "llm_price_input_usd_per_mtok": None,
    "llm_price_output_usd_per_mtok": None,
    "llm_strong_price_input_usd_per_mtok": None,
    "llm_strong_price_output_usd_per_mtok": None,
    "ai_cap_attempt_usd": Decimal("0.50"),
    "ai_cap_site_month_usd": Decimal("2.00"),
    "ai_cap_total_month_usd": Decimal("10.00"),
    "ai_max_calls": 8,
    "ai_max_fetches": 15,
    "ai_max_seconds": 900,
    "ai_max_output_tokens": 4000,
}


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    # A developer's own .env and shell must not change what these tests see.
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)
    reset_settings_cache()
    yield
    reset_settings_cache()


def test_defaults_match_the_design() -> None:
    assert get_settings().model_dump() == DEFAULTS


def test_empty_string_counts_as_not_set(monkeypatch: pytest.MonkeyPatch) -> None:
    for field in Settings.model_fields:
        monkeypatch.setenv(field.upper(), "")
    assert get_settings().model_dump() == DEFAULTS


def test_service_tokens_are_split_and_stripped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", " a , b ,")
    assert get_settings().scraper_service_tokens == ["a", "b"]


@pytest.mark.parametrize(
    ("word", "expected"),
    [("true", True), ("FALSE", False), ("1", True), ("0", False), ("Yes", True), ("No", False)],
)
def test_bool_words(monkeypatch: pytest.MonkeyPatch, word: str, expected: bool) -> None:
    monkeypatch.setenv("SCRAPER_RUN_WORKER", word)
    assert get_settings().scraper_run_worker is expected


def test_unknown_bool_word_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCRAPER_RUN_WORKER", "maybe")
    with pytest.raises(ValueError, match="SCRAPER_RUN_WORKER"):
        get_settings()


def test_money_is_read_as_decimal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_CAP_ATTEMPT_USD", "0.25")
    assert get_settings().ai_cap_attempt_usd == Decimal("0.25")


def test_price_that_is_not_set_is_none() -> None:
    assert get_settings().llm_price_input_usd_per_mtok is None


def test_dotenv_file_is_read(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # setenv then delenv makes monkeypatch remove what load_dotenv adds.
    monkeypatch.setenv("SCRAPER_PORT", "")
    monkeypatch.delenv("SCRAPER_PORT")
    (tmp_path / ".env").write_text("SCRAPER_PORT=9000\n")
    assert get_settings().scraper_port == 9000


def test_secrets_are_not_in_the_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCRAPER_SERVICE_TOKENS", "invented-token")
    monkeypatch.setenv("GEMINI_API_KEY", "invented-key")
    assert "invented" not in repr(get_settings())


def test_settings_are_cached_until_reset() -> None:
    first = get_settings()
    assert get_settings() is first
    reset_settings_cache()
    assert get_settings() is not first
