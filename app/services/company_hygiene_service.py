"""Company universe hygiene: deactivate stale/shell names and purge stale scores."""

from __future__ import annotations

from datetime import date, timedelta

import structlog
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.constants import SHELL_SYMBOL_DENYLIST
from app.models.company import (
    LISTING_STATUS_DELISTED,
    LISTING_STATUS_NORMAL,
    Company,
    actively_listed,
    is_company_actively_listed,
)
from app.models.composite_score import CompositeScore
from app.models.daily_price import DailyPrice
from app.models.watchlist_item import WatchlistItem

_log = structlog.get_logger(__name__)


async def _latest_universe_price_date(db: AsyncSession) -> date | None:
    result = await db.execute(select(func.max(DailyPrice.date)))
    return result.scalar_one_or_none()


async def deactivate_illiquid_companies(db: AsyncSession) -> list[str]:
    """Mark companies with no price bar since the illiquidity cutoff as delisted."""
    universe_latest = await _latest_universe_price_date(db)
    if universe_latest is None:
        return []

    threshold_days = settings.ILLIQUID_SESSIONS_THRESHOLD * 2
    cutoff = universe_latest - timedelta(days=threshold_days)

    active_result = await db.execute(
        select(Company.id, Company.symbol).where(actively_listed())
    )
    active_rows = active_result.all()
    if not active_rows:
        return []

    company_ids = [row.id for row in active_rows]
    latest_per_company = (
        select(
            DailyPrice.company_id,
            func.max(DailyPrice.date).label("latest_date"),
        )
        .where(DailyPrice.company_id.in_(company_ids))
        .group_by(DailyPrice.company_id)
        .subquery()
    )
    price_result = await db.execute(select(latest_per_company))
    latest_by_id = {row.company_id: row.latest_date for row in price_result.all()}

    stale_symbols: list[str] = []
    stale_ids: list[int] = []
    for row in active_rows:
        latest_date = latest_by_id.get(row.id)
        if latest_date is None or latest_date < cutoff:
            stale_symbols.append(row.symbol)
            stale_ids.append(row.id)

    if not stale_ids:
        return []

    today = date.today()
    await db.execute(
        update(Company)
        .where(Company.id.in_(stale_ids))
        .values(
            is_active=False,
            listing_status=LISTING_STATUS_DELISTED,
            listing_status_as_of=today,
        )
    )
    for sym in stale_symbols:
        _log.warning(
            "company_hygiene.illiquid_deactivated",
            symbol=sym,
            cutoff=str(cutoff),
            universe_latest=str(universe_latest),
        )
    return sorted(stale_symbols)


async def deactivate_denylist(db: AsyncSession) -> list[str]:
    """Force-deactivate known shell/zombie symbols even if PSX still lists them."""
    if not SHELL_SYMBOL_DENYLIST:
        return []

    result = await db.execute(
        select(Company).where(
            Company.symbol.in_(sorted(SHELL_SYMBOL_DENYLIST)),
            actively_listed(),
        )
    )
    companies = list(result.scalars().all())
    if not companies:
        return []

    today = date.today()
    symbols = [c.symbol for c in companies]
    await db.execute(
        update(Company)
        .where(Company.id.in_([c.id for c in companies]))
        .values(
            is_active=False,
            listing_status=LISTING_STATUS_DELISTED,
            listing_status_as_of=today,
        )
    )
    for sym in symbols:
        _log.warning("company_hygiene.denylist_deactivated", symbol=sym)
    return sorted(symbols)


async def purge_inactive_scores(db: AsyncSession) -> int:
    """Delete composite_scores rows for companies that are not actively listed."""
    inactive_ids_sq = (
        select(Company.id).where(~actively_listed()).subquery()
    )
    result = await db.execute(
        delete(CompositeScore).where(
            CompositeScore.company_id.in_(select(inactive_ids_sq.c.id))
        )
    )
    deleted = result.rowcount if result.rowcount is not None else 0
    if deleted:
        _log.info("company_hygiene.scores_purged", rows=deleted)
    return deleted


async def prune_inactive_watchlist(db: AsyncSession) -> int:
    """Remove watchlist rows for companies no longer actively listed."""
    inactive_ids_sq = select(Company.id).where(~actively_listed()).subquery()
    result = await db.execute(
        delete(WatchlistItem).where(
            WatchlistItem.company_id.in_(select(inactive_ids_sq.c.id))
        )
    )
    removed = result.rowcount if result.rowcount is not None else 0
    if removed:
        _log.info("company_hygiene.watchlist_pruned", rows=removed)
    return removed


async def run_company_hygiene(db: AsyncSession) -> dict[str, int | list[str]]:
    """Full hygiene pass: denylist, illiquid deactivation, score + watchlist purge."""
    denylist = await deactivate_denylist(db)
    illiquid = await deactivate_illiquid_companies(db)
    scores_purged = await purge_inactive_scores(db)
    watchlist_pruned = await prune_inactive_watchlist(db)

    deactivated = sorted(set(denylist) | set(illiquid))
    _log.info(
        "company_hygiene.complete",
        deactivated=len(deactivated),
        scores_purged=scores_purged,
        watchlist_pruned=watchlist_pruned,
    )
    return {
        "deactivated_symbols": deactivated,
        "denylist_count": len(denylist),
        "illiquid_count": len(illiquid),
        "scores_purged": scores_purged,
        "watchlist_pruned": watchlist_pruned,
    }


def is_investable_company(company: Company) -> bool:
    """Python-side guard mirroring discovery surfaces."""
    return is_company_actively_listed(company) and company.symbol not in SHELL_SYMBOL_DENYLIST
