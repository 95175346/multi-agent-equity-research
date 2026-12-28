"""Standalone FastAPI entry point for the research platform."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.app.api.config import router as config_router
from backend.app.api.research import router as research_router
from backend.app.core.config import get_settings, validate_runtime_settings
from backend.app.core.database import (
    close_mongo,
    close_redis,
    get_mongo_db_sync,
    get_redis_client,
    init_redis,
)
from backend.app.core.response import ok
from backend.app.services.config_service import build_runtime_health
from backend.app.services.queue import ResearchTaskQueue
from research_engine.persistence.indexes import ensure_indexes

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(application: FastAPI):
    settings = get_settings()
    validate_runtime_settings(settings)
    database = get_mongo_db_sync()
    ensure_indexes(database)
    redis = await init_redis()
    application.state.redis = redis
    application.state.task_queue = ResearchTaskQueue(
        redis,
        visibility_timeout=settings.QUEUE_VISIBILITY_TIMEOUT_SECONDS,
        max_attempts=settings.QUEUE_MAX_ATTEMPTS,
    )
    logger.info("research backend started database=%s", settings.MONGODB_DATABASE)
    yield
    await close_redis()
    close_mongo()


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        lifespan=lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.include_router(research_router, prefix="/api/research", tags=["research"])
    from backend.app.api.prompts import router as prompt_router
    application.include_router(prompt_router, prefix="/api/config/prompts", tags=["prompts"])
    application.include_router(config_router, prefix="/api/config", tags=["config"])

    @application.get("/health")
    def health() -> dict:
        return ok({"service": "research-backend", "status": "running", "version": settings.APP_VERSION})

    @application.get("/health/ready")
    async def readiness() -> JSONResponse:
        redis = None
        try:
            redis = get_redis_client()
        except RuntimeError:
            redis = None
        report = await build_runtime_health(settings, redis_client=redis)
        return JSONResponse(
            status_code=200 if report.get("ready") else 503,
            content=ok(report, message="ready" if report.get("ready") else "not ready"),
        )

    @application.get("/api/research/health")
    def research_health() -> dict:
        return ok({"service": "research-backend", "status": "running", "version": settings.APP_VERSION})

    return application


app = create_app()
