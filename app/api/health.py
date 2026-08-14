import structlog
from fastapi import APIRouter
from sqlalchemy import text

from app.core.constants import APP_VERSION
from app.core.db import async_session_factory
from app.services import report_service

router = APIRouter(tags=["health"])
logger: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)


@router.get("/health")
async def health_check() -> dict[str, str | int]:
    """Return service health including database connectivity and scored company count."""
    try:
        async with async_session_factory() as session:
            await session.execute(text("SELECT 1"))
            scored_companies = await report_service.get_scored_companies_count(session)
        return {
            "status": "ok",
            "db": "connected",
            "version": APP_VERSION,
            "scored_companies": scored_companies,
        }
    except Exception:
        logger.warning("health_check_db_failed")
        return {
            "status": "error",
            "db": "disconnected",
            "version": APP_VERSION,
            "scored_companies": 0,
        }
