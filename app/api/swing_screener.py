"""Swing screener JSON API + HTML page (content-negotiated on the same path)."""

import structlog
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_session
from app.core.templates import templates
from app.schemas.swing_screener import SwingScreenerResponse
from app.services.swing_screener_service import run_swing_screener

router = APIRouter(prefix="/swing-screener", tags=["swing-screener"])
_log = structlog.get_logger(__name__)


def _is_browser_request(request: Request) -> bool:
    accept = request.headers.get("accept", "")
    return "text/html" in accept and "application/json" not in accept.split(",")[0]


def _build_overrides(
    *,
    min_avg_traded_value: float | None,
    min_avg_volume: int | None,
    atr_pct_min: float | None,
    atr_pct_max: float | None,
) -> dict[str, float | int] | None:
    overrides: dict[str, float | int] = {}
    if min_avg_traded_value is not None:
        overrides["min_avg_traded_value"] = min_avg_traded_value
    if min_avg_volume is not None:
        overrides["min_avg_volume"] = min_avg_volume
    if atr_pct_min is not None:
        overrides["atr_pct_min"] = atr_pct_min
    if atr_pct_max is not None:
        overrides["atr_pct_max"] = atr_pct_max
    return overrides or None


@router.get("")
async def swing_screener(
    request: Request,
    min_avg_traded_value: float | None = Query(default=None),
    min_avg_volume: int | None = Query(default=None),
    atr_pct_min: float | None = Query(default=None),
    atr_pct_max: float | None = Query(default=None),
    db: AsyncSession = Depends(get_session),
) -> Response:
    """Browser nav → HTML shell; API clients → live swing screener JSON."""
    if _is_browser_request(request):
        _log.info("pages.swing_screener")
        return templates.TemplateResponse(
            request=request,
            name="pages/swing_screener.html",
            context={
                "active_page": "swing",
                "defaults": {
                    "min_avg_traded_value": settings.SWING_MIN_AVG_TRADED_VALUE,
                    "min_avg_volume": settings.SWING_MIN_AVG_VOLUME,
                    "atr_pct_min": settings.SWING_ATR_PCT_MIN,
                    "atr_pct_max": settings.SWING_ATR_PCT_MAX,
                },
            },
        )

    result: SwingScreenerResponse = await run_swing_screener(
        db,
        overrides=_build_overrides(
            min_avg_traded_value=min_avg_traded_value,
            min_avg_volume=min_avg_volume,
            atr_pct_min=atr_pct_min,
            atr_pct_max=atr_pct_max,
        ),
    )
    return JSONResponse(result.model_dump(mode="json"))
