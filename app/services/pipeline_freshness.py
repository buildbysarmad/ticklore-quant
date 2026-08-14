"""Pipeline freshness checks — skip scrapes when today's data is already in the DB."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.core.market_hours import last_trading_session_date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.annual_fundamental import AnnualFundamental
from app.models.company import Company, actively_listed
from app.models.composite_score import CompositeScore
from app.models.daily_price import DailyPrice
from app.models.macro_snapshot import MacroSnapshot

_PKT = ZoneInfo("Asia/Karachi")
# Allow a few delisted / no-data symbols when judging universe coverage.
_COVERAGE_SLACK = 5
_MIN_COVERAGE_RATIO = 0.9


def pkt_today() -> date:
    return datetime.now(_PKT).date()


def pkt_today_start() -> datetime:
    return datetime.combine(pkt_today(), time.min, tzinfo=_PKT)


async def count_active_companies(db: AsyncSession) -> int:
    result = await db.execute(
        select(func.count()).select_from(Company).where(actively_listed())
    )
    return int(result.scalar_one() or 0)


def _coverage_ok(covered: int, active: int) -> bool:
    if active == 0:
        return True
    threshold = max(1, int(active * _MIN_COVERAGE_RATIO))
    return covered >= threshold or covered >= active - _COVERAGE_SLACK


async def is_macro_fresh_today(db: AsyncSession) -> bool:
    today = pkt_today()
    result = await db.execute(
        select(MacroSnapshot).where(MacroSnapshot.snapshot_date == today)
    )
    row = result.scalar_one_or_none()
    if row is None:
        return False
    return row.pkr_usd is not None or row.sbp_policy_rate is not None


async def is_prices_fresh_today(db: AsyncSession) -> bool:
    """True when most active companies already have EOD rows for the latest session."""
    active = await count_active_companies(db)
    if active == 0:
        return True

    target_date = last_trading_session_date()

    result = await db.execute(
        select(func.count(func.distinct(DailyPrice.company_id)))
        .select_from(DailyPrice)
        .join(Company, Company.id == DailyPrice.company_id)
        .where(actively_listed(), DailyPrice.date == target_date)
    )
    covered = int(result.scalar_one() or 0)
    return _coverage_ok(covered, active)


async def is_fundamentals_fresh_today(db: AsyncSession) -> bool:
    """True when most active companies were annual-scraped since midnight PKT."""
    return await is_fundamentals_fresh_within(db, days=1)


async def is_fundamentals_fresh_within(
    db: AsyncSession,
    days: int | None = None,
) -> bool:
    """True when most active companies were annual-scraped within *days* (PKT calendar)."""
    from app.core.config import settings

    if days is None:
        days = settings.FUNDAMENTALS_REFRESH_DAYS
    days = max(1, int(days))

    active = await count_active_companies(db)
    if active == 0:
        return True

    since = datetime.now(_PKT) - timedelta(days=days)
    result = await db.execute(
        select(func.count(func.distinct(AnnualFundamental.company_id)))
        .select_from(AnnualFundamental)
        .join(Company, Company.id == AnnualFundamental.company_id)
        .where(actively_listed(), AnnualFundamental.scraped_at >= since)
    )
    covered = int(result.scalar_one() or 0)
    return _coverage_ok(covered, active)


async def company_fundamentals_scraped_today(
    db: AsyncSession,
    company_id: int,
) -> bool:
    since = pkt_today_start()
    result = await db.execute(
        select(func.max(AnnualFundamental.scraped_at)).where(
            AnnualFundamental.company_id == company_id
        )
    )
    max_scraped: datetime | None = result.scalar_one_or_none()
    if max_scraped is None:
        return False
    if max_scraped.tzinfo is None:
        max_scraped = max_scraped.replace(tzinfo=ZoneInfo("UTC"))
    return max_scraped >= since


async def is_scores_fresh_today(db: AsyncSession) -> bool:
    active = await count_active_companies(db)
    if active == 0:
        return True

    since = pkt_today_start()
    result = await db.execute(
        select(func.count(func.distinct(CompositeScore.company_id)))
        .select_from(CompositeScore)
        .join(Company, Company.id == CompositeScore.company_id)
        .where(actively_listed(), CompositeScore.scored_at >= since)
    )
    covered = int(result.scalar_one() or 0)
    return _coverage_ok(covered, active)


async def is_external_refresh_complete_today(db: AsyncSession) -> bool:
    """Daily quant path: macro + prices + scores today; fundamentals within refresh window."""
    return (
        await is_macro_fresh_today(db)
        and await is_prices_fresh_today(db)
        and await is_fundamentals_fresh_within(db)
        and await is_scores_fresh_today(db)
    )
