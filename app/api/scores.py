import asyncio
import uuid

import structlog
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import async_session_factory, get_session
from app.schemas.score import ScoringRunSummary
from app.services import report_service
from app.services.score_service import run_full_scoring

router = APIRouter(prefix="/scores", tags=["scores"])
_log = structlog.get_logger(__name__)


@router.get("/latest", response_model=ScoringRunSummary)
async def get_latest_scoring(
    db: AsyncSession = Depends(get_session),
) -> ScoringRunSummary:
    return await report_service.get_scoring_run_summary(db)


async def _run_scoring_background() -> None:
    """Run the full scoring pipeline in the background with its own session."""
    try:
        async with async_session_factory() as db:
            await run_full_scoring(db)
            await db.commit()
    except Exception as exc:
        _log.error("scores.trigger.background_failed", error=str(exc))


@router.post("/trigger")
async def trigger_rescore() -> dict[str, str]:
    """Trigger a full-universe rescore in the background. Returns immediately."""
    job_id = str(uuid.uuid4())
    asyncio.create_task(_run_scoring_background())
    _log.info("scores.trigger.dispatched", job_id=job_id)
    return {"status": "triggered", "job_id": job_id}
