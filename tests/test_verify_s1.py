"""The stage S1 check script (ticket T-307, SDD 18)."""

import re
import subprocess
import sys
from pathlib import Path

import psycopg
import pytest

import verify_s1
from src.config import get_settings, reset_settings_cache

ROOT = Path(__file__).resolve().parent.parent


def test_script_passes_and_drops_its_database() -> None:
    result = subprocess.run(
        [sys.executable, "verify_s1.py"], cwd=ROOT, capture_output=True, text=True, timeout=300, check=False
    )
    lines = result.stdout.splitlines()
    assert result.returncode == 0, result.stdout + result.stderr
    assert len([line for line in lines if line.startswith("PASS ")]) == 16, result.stdout
    assert [line for line in lines if line.startswith("FAIL")] == []
    assert lines[-1].startswith("16 of 16 checks passed")

    [name] = re.findall(r"database (job_scraper_test_[0-9a-f]{12}) created and dropped", lines[-1])
    reset_settings_cache()
    with psycopg.connect(get_settings().test_database_url) as conn:
        left = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
    assert left is None


@pytest.mark.parametrize(
    "name",
    ["job_scraper", "postgres", "job_scraper_test_", "job_scraper_test_ABCDEF123456", "x_job_scraper_test_0"],
)
def test_refuses_other_database_names(name: str) -> None:
    with pytest.raises(verify_s1.RefusedDatabase):
        verify_s1.checked_name(name)


def test_accepts_a_throwaway_name() -> None:
    assert verify_s1.checked_name("job_scraper_test_0123456789ab") == "job_scraper_test_0123456789ab"


def test_refuses_a_database_url_that_is_not_a_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://user@127.0.0.1:5434/job_scraper")
    reset_settings_cache()
    try:
        with pytest.raises(verify_s1.RefusedDatabase):
            verify_s1.guard_database_url()
    finally:
        reset_settings_cache()
