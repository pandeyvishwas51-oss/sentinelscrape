"""
FastAPI application entry point.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.sentinel_controller.api import detection, fingerprint, patches, websocket
from src.sentinel_controller.config import settings
from src.sentinel_controller.core.fingerprint_store import FingerprintStore
from src.sentinel_controller.core.probe_scheduler import ProbeScheduler
from src.sentinel_controller.db.postgres import close_db, init_db
from src.sentinel_controller.db.redis_client import close_redis, get_redis, init_redis
from src.shared.utils import setup_logging

logger = setup_logging(settings.LOG_LEVEL)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup: init DB, Redis, start background probe scheduler. Shutdown: cleanup."""
    db_ok = False
    redis_ok = False

    try:
        await init_db()
        db_ok = True
    except Exception as e:
        logger.error("Failed to init DB (continuing degraded): %s", e)

    try:
        await init_redis()
        redis_ok = True
    except Exception as e:
        logger.error("Failed to init Redis (continuing degraded): %s", e)

    app.state.probe_scheduler = ProbeScheduler()
    app.state.fingerprint_store = FingerprintStore()
    app.state.db_ok = db_ok
    app.state.redis_ok = redis_ok

    scheduler_task = None
    if redis_ok:
        scheduler_task = asyncio.create_task(app.state.probe_scheduler.run())
    else:
        logger.warning("Probe scheduler not started — Redis unavailable")

    yield

    if scheduler_task:
        app.state.probe_scheduler.running = False
        scheduler_task.cancel()
        try:
            await scheduler_task
        except asyncio.CancelledError:
            pass

    await close_db()
    await close_redis()


app = FastAPI(
    title="SentinelScrape Controller",
    description="Adaptive anti-bot reverse-engineering engine",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS: '*' + credentials is unsafe/invalid in browsers. If origins are '*',
# disable credentials. Production should set CORS_ORIGINS explicitly.
_cors_origins = [o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()]
_allow_credentials = True
if not _cors_origins or _cors_origins == ["*"]:
    _cors_origins = ["*"]
    _allow_credentials = False

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=_allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(fingerprint.router, prefix="/api/v1", tags=["fingerprint"])
app.include_router(detection.router, prefix="/api/v1", tags=["detection"])
app.include_router(patches.router, prefix="/api/v1", tags=["patches"])
app.include_router(websocket.router, prefix="/ws/v1", tags=["websocket"])


@app.get("/health")
async def health_check():
    """Liveness probe for Kubernetes."""
    return {"status": "healthy", "version": "1.0.0"}


@app.get("/ready")
async def readiness_check():
    """
    Readiness probe. Checks DB and Redis connectivity.

    Returns HTTP 503 when dependencies are down so orchestrators
    (Docker/K8s) stop routing traffic until the control plane is usable.
    """
    from fastapi.responses import JSONResponse

    checks = {"database": False, "redis": False}
    try:
        from src.sentinel_controller.db.postgres import fetchval

        val = await fetchval("SELECT 1")
        checks["database"] = val == 1
    except Exception:
        pass

    try:
        redis = await get_redis()
        checks["redis"] = bool(await redis.ping())
    except Exception:
        pass

    ready = all(checks.values())
    body = {
        "status": "ready" if ready else "not_ready",
        "checks": checks,
    }
    if not ready:
        return JSONResponse(status_code=503, content=body)
    return body


def main():
    import uvicorn

    uvicorn.run(
        "src.sentinel_controller.main:app",
        host=settings.API_HOST,
        port=settings.API_PORT,
        workers=settings.API_WORKERS,
        log_level=settings.LOG_LEVEL.lower(),
    )


if __name__ == "__main__":
    main()
