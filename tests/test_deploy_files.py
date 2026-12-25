"""The files that run the scraper as a container (ticket T-608, SDD 19). Nothing here needs Docker."""

import re
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path

import yaml

from src.config import Settings

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def compose() -> dict:
    return yaml.safe_load(read("deploy/compose.scraper.yml"))


def instructions() -> list[str]:
    """The Dockerfile's instructions, one per line, without comments and with continued lines joined."""
    lines = [line for line in read("Dockerfile").splitlines() if not line.lstrip().startswith("#")]
    joined = "\n".join(lines).replace("\\\n", " ")
    return [line.strip() for line in joined.splitlines() if line.strip()]


def ignored() -> list[str]:
    lines = read(".dockerignore").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.startswith("#")]


def test_compose_has_one_private_service_with_a_memory_limit() -> None:
    services = compose()["services"]
    assert list(services) == ["job-scraper"]
    service = services["job-scraper"]
    assert "ports" not in service
    assert "network_mode" not in service
    assert service["build"] == ".."
    assert service["mem_limit"] == "512m"
    assert service["restart"] == "unless-stopped"
    assert "http://127.0.0.1:8100/health" in service["healthcheck"]["test"][-1]
    networks = compose()["networks"]
    assert len(networks) == 1
    assert all(network["external"] is True for network in networks.values())


def test_compose_takes_every_setting_from_the_host() -> None:
    environment = compose()["services"]["job-scraper"]["environment"]
    for name, value in environment.items():
        # `:-` keeps an unset name empty without a Compose warning; the service then uses its default.
        assert value == f"${{{name}:-}}"
    assert set(environment) == {name.upper() for name in Settings.model_fields} - {"TEST_DATABASE_URL"}


def test_dockerfile_copies_only_what_the_service_runs() -> None:
    text = read("Dockerfile")
    for forbidden in ("COPY .env", "COPY . .", "--dev"):
        assert forbidden not in text
    assert instructions()[0] == "FROM python:3.12-slim"
    copied = [line.split()[1:-1] for line in instructions() if line.startswith(("COPY", "ADD"))]
    assert copied == [["pyproject.toml", "uv.lock"], ["src/"], ["db/"], ["recipes/"]]
    assert any("uv sync --locked --no-dev" in line for line in instructions())


def test_dockerfile_holds_no_secret() -> None:
    for line in instructions():
        if line.startswith(("ENV", "ARG")):
            assert not any(word in line for word in ("TOKEN", "KEY", "PASSWORD", "DATABASE_URL"))


def test_dockerfile_runs_the_service_as_a_user_that_is_not_root() -> None:
    users = [line.split()[1] for line in instructions() if line.startswith("USER ")]
    assert users and users[-1].split(":")[0] not in ("root", "0")
    assert (
        instructions()[-1] == 'CMD ["uvicorn", "src.api:app", "--host", "0.0.0.0", "--port", "8100"]'
    )


def test_dockerignore_keeps_secrets_and_local_data_out() -> None:
    patterns = ignored()
    wanted = [".env", ".env.*", ".git", ".venv", "data/", "experiments/", "tests/", "docs/", "__pycache__"]
    assert set(wanted) <= set(patterns)
    assert not [pattern for pattern in patterns if pattern.startswith("!")]  # nothing is let back in
    for name in ("app/.env", "src/.env.local", "src/server.key", "src/server.pem"):
        assert any(fnmatch(name, pattern) for pattern in patterns), name
    # The recipes are read when src/ai_prompt.py is imported, so the image must get them.
    assert not [pattern for pattern in patterns if pattern.strip("*/").startswith("recipes")]


def test_bootstrap_holds_only_the_placeholder_password() -> None:
    text = read("db/bootstrap.sql")
    assert re.findall(r"PASSWORD\s+'([^']*)'", text) == ["CHANGE_ME"]
    code = "\n".join(line for line in text.splitlines() if not line.startswith("--"))
    assert [" ".join(part.split()) for part in code.split(";") if part.strip()] == [
        "CREATE ROLE job_scraper LOGIN PASSWORD 'CHANGE_ME'",
        "CREATE DATABASE job_scraper OWNER job_scraper",
        "REVOKE CONNECT ON DATABASE job_scraper FROM PUBLIC",
    ]
    assert set(re.findall(r"\bDATABASE ([a-z]\w*)", text)) == {"job_scraper"}


def test_deploy_files_name_no_cloud_provider_and_no_host() -> None:
    cloud = re.compile(
        r"\b(aws|amazon|gcp|gcloud|google|azure|heroku|digitalocean|hetzner|cloudflare|render|vercel|fly\.io"
        r"|ecr|gcr|ghcr|cloud run|kubernetes)\b",
        re.IGNORECASE,
    )
    address = re.compile(r"\b[a-z0-9-]+\.(com|net|org|io|dev|app|cloud|ai|co)\b", re.IGNORECASE)
    files = [path for path in DEPLOY.rglob("*") if path.is_file()]
    assert files
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert not cloud.search(text), path.name
        assert not address.search(text), path.name
        # The only addresses are the container itself and the service's name on the private network.
        assert set(re.findall(r"https?://([^/:\s'\"`]+)", text)) <= {"127.0.0.1", "job-scraper"}, path.name


def test_memory_check_runs_and_reports_a_number(db: str) -> None:
    # Its own process, so the peak it reads is its own. It makes and drops its own database; `db` is
    # here so that TEST_DATABASE_URL is loaded and the test server is known to work.
    done = subprocess.run(
        [sys.executable, "-m", "experiments.memory_check", "--jobs", "200"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr
    assert "jobs seen: 200" in done.stdout
    assert "job pages read: 200" in done.stdout
    peak = re.search(r"^peak memory MB: (\d+\.\d)$", done.stdout, re.MULTILINE)
    assert peak and float(peak.group(1)) > 0
