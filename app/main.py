from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI

from app.api.router import router
from app.core.config import settings
from app.core.db import engine
from app.core.logging import configure_logging

# Configure logging before any log calls
configure_logging(settings.LOG_LEVEL, settings.LOG_FORMAT)

logger: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    logger.info("ticklore_quant_starting", port=settings.APP_PORT)
    yield
    await engine.dispose()
    logger.info("ticklore_quant_stopped")


app = FastAPI(
    title="ticklore-quant",
    version="0.1.0",
    description="Deep fundamental analysis satellite for PSX / KSE-100",
    lifespan=lifespan,
)

app.include_router(router)
