"""Watchlist service: single-user watchlist CRUD + enriched reads."""

from __future__ import annotations

from datetime import datetime, timezone

import structlog
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.company import Company, is_company_actively_listed
from app.models.composite_score import CompositeScore
from app.models.daily_price import DailyPrice
from app.models.sector import Sector
from app.models.watchlist_item import WatchlistItem
from app.schemas.watchlist import WatchlistItemResponse

_log = structlog.get_logger(__name__)


async def list_watchlist(db: AsyncSession) -> list[WatchlistItemResponse]:
    """Return watched companies enriched with latest score, price, and delta.

    Keeps watchlist rows even if a name later leaves the actively-listed set,
    but always attaches the freshest score/price row (max scored_at / max date).
    """
    latest_score_sq = (
        select(
            CompositeScore.company_id,
            func.max(CompositeScore.scored_at).label("max_scored_at"),
        )
        .group_by(CompositeScore.company_id)
        .subquery()
    )
    latest_price_sq = (
        select(
            DailyPrice.company_id,
            func.max(DailyPrice.date).label("max_date"),
        )
        .group_by(DailyPrice.company_id)
        .subquery()
    )

    stmt = (
        select(
            WatchlistItem,
            Company,
            Sector.name.label("sector_name"),
            CompositeScore,
            DailyPrice.close.label("latest_close"),
        )
        .join(Company, WatchlistItem.company_id == Company.id)
        .outerjoin(Sector, Company.sector_id == Sector.id)
        .outerjoin(latest_score_sq, Company.id == latest_score_sq.c.company_id)
        .outerjoin(
            CompositeScore,
            and_(
                CompositeScore.company_id == latest_score_sq.c.company_id,
                CompositeScore.scored_at == latest_score_sq.c.max_scored_at,
            ),
        )
        .outerjoin(latest_price_sq, Company.id == latest_price_sq.c.company_id)
        .outerjoin(
            DailyPrice,
            and_(
                DailyPrice.company_id == latest_price_sq.c.company_id,
                DailyPrice.date == latest_price_sq.c.max_date,
            ),
        )
        .order_by(WatchlistItem.added_at.desc())
    )
    rows = (await db.execute(stmt)).all()

    items: list[WatchlistItemResponse] = []
    for row in rows:
        wl: WatchlistItem = row.WatchlistItem
        score: CompositeScore | None = row.CompositeScore
        delta = None
        signal_changed = False
        if score is not None and wl.score_at_add is not None:
            delta = score.composite_score - wl.score_at_add
        if score is not None and wl.signal_at_add is not None:
            signal_changed = score.signal != wl.signal_at_add
        items.append(
            WatchlistItemResponse(
                symbol=row.Company.symbol,
                name=row.Company.name,
                sector_name=row.sector_name,
                is_bank=row.Company.is_bank,
                added_at=wl.added_at,
                note=wl.note,
                score_at_add=wl.score_at_add,
                signal_at_add=wl.signal_at_add,
                composite_score=score.composite_score if score else None,
                signal=score.signal if score else None,
                signal_strength=score.signal_strength if score else None,
                confidence=score.confidence if score else None,
                scored_at=score.scored_at if score else None,
                latest_close=row.latest_close,
                delta_since_add=delta,
                signal_changed=signal_changed,
            )
        )
    return items


async def add_to_watchlist(
    db: AsyncSession, symbol: str, note: str | None = None
) -> WatchlistItemResponse | None:
    """Add a company to the watchlist, snapshotting its current score.

    Returns None when the symbol does not exist. Re-adding an existing symbol
    is a no-op (existing snapshot preserved).
    """
    log = _log.bind(symbol=symbol)

    company = (
        await db.execute(select(Company).where(Company.symbol == symbol.upper()))
    ).scalar_one_or_none()
    if company is None:
        log.warning("watchlist.add.company_not_found")
        return None
    if not is_company_actively_listed(company):
        log.warning(
            "watchlist.add.not_actively_listed",
            listing_status=company.listing_status,
        )
        return None

    existing = (
        await db.execute(
            select(WatchlistItem).where(WatchlistItem.company_id == company.id)
        )
    ).scalar_one_or_none()

    if existing is None:
        latest_score = (
            await db.execute(
                select(CompositeScore)
                .where(CompositeScore.company_id == company.id)
                .order_by(CompositeScore.scored_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

        item = WatchlistItem(
            company_id=company.id,
            added_at=datetime.now(timezone.utc),
            score_at_add=latest_score.composite_score if latest_score else None,
            signal_at_add=latest_score.signal if latest_score else None,
            note=note,
        )
        db.add(item)
        await db.flush()
        log.info("watchlist.add.created", company_id=company.id)

    for enriched in await list_watchlist(db):
        if enriched.symbol == company.symbol:
            return enriched
    return None


async def remove_from_watchlist(db: AsyncSession, symbol: str) -> bool:
    """Remove a company from the watchlist. Returns False when not present."""
    company_id = (
        await db.execute(select(Company.id).where(Company.symbol == symbol.upper()))
    ).scalar_one_or_none()
    if company_id is None:
        return False

    item = (
        await db.execute(
            select(WatchlistItem).where(WatchlistItem.company_id == company_id)
        )
    ).scalar_one_or_none()
    if item is None:
        return False

    await db.delete(item)
    await db.flush()
    _log.info("watchlist.removed", symbol=symbol.upper())
    return True


async def watched_symbols(db: AsyncSession) -> set[str]:
    """Return the set of currently watched symbols (for UI toggle state)."""
    rows = (
        await db.execute(
            select(Company.symbol).join(
                WatchlistItem, WatchlistItem.company_id == Company.id
            )
        )
    ).all()
    return {r[0] for r in rows}
