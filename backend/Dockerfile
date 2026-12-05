# ONTELYS API — FastAPI + analytics stack. Multi-stage: dependencies are resolved from uv.lock.
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv
# libgomp1: OpenMP runtime required by LightGBM
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv

FROM base AS deps
WORKDIR /app/backend
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

FROM base AS runtime
WORKDIR /app/backend
COPY --from=deps /opt/venv /opt/venv
COPY . .
RUN useradd --create-home --uid 10001 ontelys && mkdir -p /app/data/raw /app/artifacts \
    && chown -R ontelys /app
USER ontelys
ENV PATH="/opt/venv/bin:$PATH" \
    ONTELYS_DATA_DIR=/app/data/raw \
    ONTELYS_ARTIFACTS_DIR=/app/artifacts \
    ONTELYS_ENV=production \
    PORT=8000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/api/health', timeout=4)"
# Bootstrap is idempotent: generates synthetic data if absent, migrates, ingests, trains, then serves.
CMD ["sh", "-c", "python -m ontelys.cli bootstrap && exec uvicorn ontelys.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers"]
