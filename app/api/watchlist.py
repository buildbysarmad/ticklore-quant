"""Single-user watchlist JSON mutating endpoints.

GET /analyzer/watchlist is content-negotiated in pages.py (HTML page vs JSON list)
so the browser nav and the API share one URL without shadowing each other.
"""

import structlog
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.schemas.watchlist import WatchlistAddRequest, WatchlistItemResponse
from app.services import watchlist_service

router = APIRouter(prefix="/watchlist", tags=["watchlist"])
_log = structlog.get_logger(__name__)


@router.post("", response_model=WatchlistItemResponse, status_code=201)
async def add_watchlist_item(
    payload: WatchlistAddRequest,
    db: AsyncSession = Depends(get_session),
) -> WatchlistItemResponse:
    item = await watchlist_service.add_to_watchlist(
        db, payload.symbol, note=payload.note
    )
    if item is None:
        raise HTTPException(
            status_code=404, detail=f"Company '{payload.symbol}' not found"
        )
    await db.commit()
    return item


@router.delete("/{symbol}", status_code=204)
async def remove_watchlist_item(
    symbol: str,
    db: AsyncSession = Depends(get_session),
) -> None:
    removed = await watchlist_service.remove_from_watchlist(db, symbol)
    if not removed:
        raise HTTPException(
            status_code=404, detail=f"'{symbol}' is not on the watchlist"
        )
    await db.commit()

