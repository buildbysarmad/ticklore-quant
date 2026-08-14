from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.api.router import router
from app.core.config import settings
from app.core.db import engine
from app.core.logging import configure_logging
from app.core.templates import templates
from app.services.startup_bootstrap import run_startup_bootstrap
from scheduler.jobs import create_scheduler

# Configure logging before any log calls
configure_logging(settings.LOG_LEVEL, settings.LOG_FORMAT)

logger: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)

_STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    logger.info("ticklore_quant_starting", port=settings.APP_PORT)
    scheduler: AsyncIOScheduler | None = None
    if settings.SCHEDULER_ENABLED:
        scheduler = create_scheduler()
        scheduler.start()
        app.state.scheduler = scheduler
        logger.info("scheduler_started", job_count=len(scheduler.get_jobs()))
    else:
        app.state.scheduler = None
        logger.info("scheduler_disabled", reason="SCHEDULER_ENABLED=false")

    bootstrap_task = asyncio.create_task(run_startup_bootstrap())
    app.state.startup_bootstrap_task = bootstrap_task

    yield
    bootstrap_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await bootstrap_task
    if scheduler is not None:
        scheduler.shutdown(wait=False)
        logger.info("scheduler_stopped")
    await engine.dispose()
    logger.info("ticklore_quant_stopped")


app = FastAPI(
    title="ticklore-quant",
    version="0.1.0",
    description="Deep fundamental analysis satellite for PSX / KSE-100",
    lifespan=lifespan,
)

if settings.CORS_ORIGINS:
    origins = [o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

app.mount(
    "/analyzer/static",
    StaticFiles(directory=str(_STATIC_DIR)),
    name="static",
)

app.include_router(router)


@app.get("/", include_in_schema=False)
async def root_redirect() -> RedirectResponse:
    """Bare :28402/ → admin UI."""
    return RedirectResponse(url="/analyzer/", status_code=307)


@app.get("/analyzer/scheduler/jobs")
async def scheduler_jobs() -> list[dict]:
    """List all registered scheduler jobs with their next run times."""
    sched: AsyncIOScheduler | None = getattr(app.state, "scheduler", None)
    if sched is None:
        return []
    return [
        {
            "id": job.id,
            "name": job.name,
            "next_run_time": job.next_run_time.isoformat() if job.next_run_time else None,
        }
        for job in sched.get_jobs()
    ]


@app.exception_handler(404)
async def not_found_handler(request: Request, exc: Exception) -> JSONResponse:
    accept = request.headers.get("accept", "")
    if "text/html" in accept:
        return templates.TemplateResponse(  # type: ignore[return-value]
            request=request,
            name="errors/404.html",
            context={"path": request.url.path},
            status_code=404,
        )
    return JSONResponse({"detail": "Not found"}, status_code=404)


@app.exception_handler(500)
async def server_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.error("unhandled_exception", path=request.url.path, error=str(exc))
    accept = request.headers.get("accept", "")
    if "text/html" in accept:
        return templates.TemplateResponse(  # type: ignore[return-value]
            request=request,
            name="errors/500.html",
            context={"path": request.url.path},
            status_code=500,
        )
    return JSONResponse({"detail": "Internal server error"}, status_code=500)
