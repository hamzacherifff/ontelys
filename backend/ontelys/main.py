"""FastAPI application factory."""

from __future__ import annotations

import logging
import threading
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from ontelys import __version__
from ontelys.api import routes_data, routes_decide
from ontelys.core.config import get_settings
from ontelys.core.security import client_key, limiter

log = logging.getLogger("ontelys")


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title="ONTELYS API",
        version=__version__,
        description="Decision intelligence platform (synthetic supply-chain demo).",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def guard(request: Request, call_next):
        rid = uuid.uuid4().hex[:12]
        limited = request.url.path.startswith("/api/") and not request.url.path.startswith("/api/health")
        if limited and not limiter.check(
            "global:" + client_key(request), get_settings().rate_limit_per_minute
        ):
            return JSONResponse(
                {"detail": "rate limit exceeded"},
                status_code=429,
                headers={"Retry-After": "60", "X-Request-ID": rid},
            )
        t0 = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Server-Timing"] = f"app;dur={(time.perf_counter() - t0) * 1000:.0f}"
        return response

    @app.exception_handler(ValidationError)
    async def pydantic_error(_req: Request, exc: ValidationError):
        return JSONResponse({"detail": exc.errors(include_url=False, include_context=False)}, status_code=422)

    @app.exception_handler(LookupError)
    async def lookup_error(_req: Request, exc: LookupError):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(Exception)
    async def unhandled(req: Request, exc: Exception):
        log.exception("unhandled error on %s", req.url.path)
        return JSONResponse({"detail": "internal error"}, status_code=500)  # no stack traces to clients

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": __version__}

    @app.get("/api/health/ready")
    def ready():
        from ontelys.core.analytics import scalar

        checks = {}
        try:
            checks["database"] = scalar("SELECT 1") == 1
            checks["data_loaded"] = (scalar("SELECT COUNT(*) FROM demand_daily") or 0) > 0
            checks["models_trained"] = (
                scalar("SELECT COUNT(*) FROM model_versions WHERE is_active") or 0
            ) >= 3
        except Exception:  # noqa: BLE001
            checks["database"] = False
        ok = all(checks.values())
        return JSONResponse({"ready": ok, "checks": checks}, status_code=200 if ok else 503)

    app.include_router(routes_data.router, prefix="/api")
    app.include_router(routes_decide.router, prefix="/api")

    if s.scheduler_enabled:
        threading.Thread(target=_scheduler_loop, daemon=True, name="ontelys-scheduler").start()
    return app


def _scheduler_loop() -> None:
    """In-process scheduled ingestion (single instance only). Free tiers should prefer external cron."""
    from ontelys.pipelines.engine import run_all

    while True:
        time.sleep(get_settings().scheduler_interval_minutes * 60)
        try:
            run_all(trigger="scheduled")
        except Exception:  # noqa: BLE001
            log.exception("scheduled ingestion failed")


app = create_app()
