# ONTELYS API — FastAPI + analytics stack. Multi-stage: dependencies are resolved from uv.lock.
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv
# One thread per numeric library: OpenMP (LightGBM) and BLAS otherwise size their pools from the
# host's core count, not the container's CPU quota. On Render's builder that oversubscription stalled
# model training for 2 h; on a <1 CPU free instance it only adds contention.
ENV OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 MALLOC_ARENA_MAX=2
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
# Set ONTELYS_BOOTSTRAP_ON_START=false to serve an already prepared database.
CMD ["sh", "-c", "if [ \"$ONTELYS_BOOTSTRAP_ON_START\" != false ]; then python -m ontelys.cli bootstrap || exit 1; fi; exec uvicorn ontelys.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers"]

# ---------------------------------------------------------------------------------------------------
# Self-contained public demo (default target; docker compose uses `target: runtime`).
# The synthetic world is generated, ingested and the models trained at BUILD time into a SQLite file,
# so the container starts in seconds and stays under small free-tier memory limits (bootstrap peaks
# at ~465 MiB; serving needs far less). The data is synthetic and deterministic (seed 42); anything
# written at runtime (simulation runs, decisions) is lost when the container restarts.
FROM runtime AS demo
ENV ONTELYS_DATABASE_URL=sqlite:////app/demo/ontelys.db
RUN mkdir -p /app/demo && timeout 1800 python -m ontelys.cli bootstrap && rm -f /app/demo/ontelys.db-wal /app/demo/ontelys.db-shm
ENV ONTELYS_BOOTSTRAP_ON_START=false
