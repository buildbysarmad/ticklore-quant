"""Score-change feed: what moved between the two most recent scoring runs."""

import structlog
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.schemas.score import ChangesResponse
from app.services import report_service

router = APIRouter(prefix="/changes", tags=["changes"])
_log = structlog.get_logger(__name__)


@router.get("", response_model=ChangesResponse)
async def get_changes(
    movers_limit: int = Query(default=10, ge=1, le=50),
    db: AsyncSession = Depends(get_session),
) -> ChangesResponse:
    """Signal flips and biggest composite-score moves since the previous run."""
    return await report_service.get_score_changes(db, movers_limit=movers_limit)
