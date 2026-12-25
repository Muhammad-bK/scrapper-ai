# The Job Scraper service as one container (SDD 19). No secret is baked in: the host passes every
# setting as an environment variable when the container starts.
FROM python:3.12-slim

ENV UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/app/.venv/bin:$PATH

WORKDIR /app

RUN pip install --no-cache-dir uv==0.13.10

# The locked dependencies only, without the development group.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache

# recipes/ is needed at run time: src/ai_prompt.py reads recipes/example.yaml when it is imported.
COPY src/ ./src/
COPY db/ ./db/
COPY recipes/ ./recipes/

RUN useradd --uid 10001 --no-create-home scraper
USER scraper

# All addresses inside the container. It stays private because no port is published.
CMD ["uvicorn", "src.api:app", "--host", "0.0.0.0", "--port", "8100"]
