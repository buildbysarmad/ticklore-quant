"""Screener JSON API + HTML page (content-negotiated on the same path)."""

import structlog
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.templates import templates
from app.services import report_service

router = APIRouter(prefix="/screener", tags=["screener"])
_log = structlog.get_logger(__name__)


def _is_browser_request(request: Request) -> bool:
    accept = request.headers.get("accept", "")
    # Browsers send Accept: text/html first; API clients send application/json
    return "text/html" in accept and "application/json" not in accept.split(",")[0]


@router.get("")
async def screener(
    request: Request,
    signal: str | None = Query(
        default=None,
        pattern="^(BUY|HOLD|SELL|INSUFFICIENT_RELIABLE_DATA)$",
        description="Signal filter",
    ),
    sector: str | None = Query(default=None, description="Sector slug filter"),
    is_bank: bool | None = Query(default=None),
    min_score: float | None = Query(default=None, ge=0.0, le=100.0),
    sort_by: str = Query(
        default="composite_score",
        pattern="^(composite_score|universe_rank|symbol)$",
    ),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_session),
) -> Response:
    """Browser nav → HTML shell; API clients → paginated screener rows."""
    if _is_browser_request(request):
        sectors = await report_service.get_sectors(db)
        _log.info("pages.screener")
        return templates.TemplateResponse(
            request=request,
            name="pages/screener.html",
            context={"active_page": "screener", "sectors": sectors},
        )

    result = await report_service.get_screener(
        db,
        signal=signal,
        sector=sector,
        is_bank=is_bank,
        min_score=min_score,
        sort_by=sort_by,
        limit=limit,
        offset=offset,
    )
    return JSONResponse(result.model_dump(mode="json"))
