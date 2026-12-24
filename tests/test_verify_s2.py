"""The stage S2 check script (ticket T-416, SDD 18). It uses the fake AI and fixture pages only."""

import re
import subprocess
import sys
from pathlib import Path

import psycopg

from src.config import get_settings, reset_settings_cache

ROOT = Path(__file__).resolve().parent.parent


def test_script_passes_and_drops_its_database() -> None:
    result = subprocess.run(
        [sys.executable, "verify_s2.py"], cwd=ROOT, capture_output=True, text=True, timeout=900, check=False
    )
    lines = result.stdout.splitlines()
    assert result.returncode == 0, result.stdout + result.stderr
    assert len([line for line in lines if line.startswith("PASS ")]) == 19, result.stdout
    assert [line for line in lines if line.startswith("FAIL")] == []
    assert lines[-1].startswith("19 of 19 checks passed")

    [name] = re.findall(r"database (job_scraper_test_[0-9a-f]{12}) created and dropped", lines[-1])
    reset_settings_cache()
    with psycopg.connect(get_settings().test_database_url) as conn:
        left = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
    assert left is None
