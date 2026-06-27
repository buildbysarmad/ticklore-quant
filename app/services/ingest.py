"""Ingest service: orchestrates scraping + parsing + DB upsert."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.annual_fundamental import AnnualFundamental
from app.models.company import Company
from app.models.daily_price import DailyPrice
from app.scrapers.pkfinance import PkfinanceScraper
from app.scrapers.psx_prices import OHLCVRow, PsxPriceFetcher

_BACKFILL_YEARS = 5

_log = structlog.get_logger(__name__)


def _to_decimal(value: Any) -> Decimal | None:
    """Cast a parsed value to Decimal, returning None for non-numeric."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _build_annual_row(
    record: dict[str, Any],
    company_id: int,
    scraped_at: datetime,
) -> dict[str, Any]:
    """Map a parsed annual dict to a column-value mapping for AnnualFundamental."""
    return {
        "company_id": company_id,
        "fiscal_year": int(record["fiscal_year"]),
        "total_assets": _to_decimal(record.get("total_assets")),
        "total_equity": _to_decimal(record.get("total_equity")),
        "total_liabilities": _to_decimal(record.get("total_liabilities")),
        "long_term_debt": _to_decimal(record.get("long_term_debt")),
        "short_term_debt": _to_decimal(record.get("short_term_debt")),
        "cash_equivalents": _to_decimal(record.get("cash_equivalents")),
        "retained_earnings": _to_decimal(record.get("retained_earnings")),
        "revenue": _to_decimal(record.get("revenue")),
        "gross_profit": _to_decimal(record.get("gross_profit")),
        "operating_profit": _to_decimal(record.get("operating_profit")),
        "net_profit": _to_decimal(record.get("net_profit")),
        "interest_expense": _to_decimal(record.get("interest_expense")),
        "tax_expense": _to_decimal(record.get("tax_expense")),
        "eps": _to_decimal(record.get("eps")),
        "dps": _to_decimal(record.get("dps")),
        "book_value_per_share": _to_decimal(record.get("book_value_per_share")),
        "shares_outstanding": record.get("shares_outstanding"),
        "pe_ratio": _to_decimal(record.get("pe_ratio")),
        "pb_ratio": _to_decimal(record.get("pb_ratio")),
        "ev_ebitda": _to_decimal(record.get("ev_ebitda")),
        "dividend_yield": _to_decimal(record.get("dividend_yield")),
        "roe": _to_decimal(record.get("roe")),
        "roce": _to_decimal(record.get("roce")),
        "roa": _to_decimal(record.get("roa")),
        "net_margin": _to_decimal(record.get("net_margin")),
        "operating_margin": _to_decimal(record.get("operating_margin")),
        "gross_margin": _to_decimal(record.get("gross_margin")),
        "current_ratio": _to_decimal(record.get("current_ratio")),
        "debt_to_equity": _to_decimal(record.get("debt_to_equity")),
        "interest_coverage": _to_decimal(record.get("interest_coverage")),
        "revenue_growth_yoy": _to_decimal(record.get("revenue_growth_yoy")),
        "earnings_growth_yoy": _to_decimal(record.get("earnings_growth_yoy")),
        "source": "pkfinance",
        "scraped_at": scraped_at,
    }


async def ingest_company_fundamentals(
    symbol: str,
    db: AsyncSession,
    scraper: PkfinanceScraper | None = None,
) -> None:
    """Fetch and upsert annual fundamentals for *symbol* into the database.

    Looks up the company by symbol (must already exist in the companies table).
    Calls scraper.fetch_annual() which respects rate limits and the in-memory cache.
    Upserts each fiscal year record using PostgreSQL ON CONFLICT DO UPDATE.

    Args:
        symbol:  PSX ticker symbol (e.g. "ENGRO").
        db:      Async SQLAlchemy session (caller owns commit/rollback).
        scraper: Optional pre-configured PkfinanceScraper. If None, a fresh
                 instance is created (loads cookies from ~/.ticklore-quant/).
    """
    log = _log.bind(symbol=symbol)

    if scraper is None:
        scraper = PkfinanceScraper()

    # 1. Look up company
    result = await db.execute(select(Company).where(Company.symbol == symbol))
    company: Company | None = result.scalar_one_or_none()
    if company is None:
        log.error("ingest.company_not_found", symbol=symbol)
        raise ValueError(f"Company with symbol '{symbol}' not found in the database.")

    log.info("ingest.annual.start", company_id=company.id)

    # 2. Fetch + parse via scraper
    records = await scraper.fetch_annual(symbol)
    if not records:
        log.warning("ingest.annual.no_records", symbol=symbol)
        return

    # 3. Upsert each fiscal year
    scraped_at = datetime.now(timezone.utc)
    for record in records:
        row = _build_annual_row(record, company.id, scraped_at)
        stmt = pg_insert(AnnualFundamental).values(**row)
        stmt = stmt.on_conflict_do_update(
            index_elements=["company_id", "fiscal_year"],
            set_={
                col: stmt.excluded[col]
                for col in row
                if col not in {"company_id", "fiscal_year"}
            },
        )
        await db.execute(stmt)

    await db.flush()
    log.info(
        "ingest.annual.complete",
        company_id=company.id,
        upserted=len(records),
        years=[r.get("fiscal_year") for r in records],
    )


async def ingest_prices(
    symbol: str,
    db: AsyncSession,
    fetcher: PsxPriceFetcher | None = None,
    end_date: date | None = None,
) -> dict[str, int]:
    """Fetch and upsert EOD price data for *symbol* using delta-fetch.

    Queries the database for the latest date already stored, then requests
    only dates from (latest_date + 1 day) onward. If no data exists for
    the symbol a 5-year backfill window is used.

    Duplicate dates are silently ignored via ON CONFLICT DO NOTHING so this
    function is safe to call repeatedly.

    Args:
        symbol:   PSX ticker (e.g. "ENGRO").
        db:       Async SQLAlchemy session (caller owns commit/rollback).
        fetcher:  Optional PsxPriceFetcher. A fresh instance is created if None.
        end_date: Upper bound for fetch window. Defaults to today.

    Returns:
        Mapping with keys "new_rows" and "skipped_rows".

    Raises:
        ValueError: If the company symbol is not found in the database.
    """
    log = _log.bind(symbol=symbol)

    if fetcher is None:
        fetcher = PsxPriceFetcher()

    if end_date is None:
        end_date = date.today()

    # 1. Look up company
    result = await db.execute(select(Company).where(Company.symbol == symbol))
    company: Company | None = result.scalar_one_or_none()
    if company is None:
        log.error("ingest.prices.company_not_found", symbol=symbol)
        raise ValueError(f"Company with symbol '{symbol}' not found in the database.")

    # 2. Delta fetch: find latest stored date for this company
    latest_result = await db.execute(
        select(func.max(DailyPrice.date)).where(DailyPrice.company_id == company.id)
    )
    latest_date: date | None = latest_result.scalar_one_or_none()

    if latest_date is None:
        start_date = end_date - timedelta(days=365 * _BACKFILL_YEARS)
    else:
        start_date = latest_date + timedelta(days=1)

    if start_date > end_date:
        log.info(
            "ingest.prices.already_up_to_date",
            latest=str(latest_date),
            end=str(end_date),
        )
        return {"new_rows": 0, "skipped_rows": 0}

    log.info(
        "ingest.prices.start",
        company_id=company.id,
        start=str(start_date),
        end=str(end_date),
    )

    # 3. Fetch rows via psxdata
    rows: list[OHLCVRow] = await fetcher.fetch_eod_history(symbol, start_date, end_date)
    if not rows:
        log.info(
            "ingest.prices.no_rows",
            start=str(start_date),
            end=str(end_date),
        )
        return {"new_rows": 0, "skipped_rows": 0}

    # 4. Bulk upsert — ON CONFLICT DO NOTHING preserves immutability of price history
    rows_data = [
        {
            "company_id": company.id,
            "date": r.date,
            "open": r.open,
            "high": r.high,
            "low": r.low,
            "close": r.close,
            "volume": r.volume,
        }
        for r in rows
    ]
    stmt = pg_insert(DailyPrice).values(rows_data)
    stmt = stmt.on_conflict_do_nothing(constraint="uq_daily_prices_company_date")
    exec_result = await db.execute(stmt)
    await db.flush()

    new_rows: int = exec_result.rowcount if exec_result.rowcount is not None else len(rows)
    skipped_rows: int = len(rows) - new_rows

    log.info(
        "ingest.prices.complete",
        symbol=symbol,
        company_id=company.id,
        new_rows=new_rows,
        skipped_rows=skipped_rows,
        date_range=f"{start_date} → {end_date}",
    )
    return {"new_rows": new_rows, "skipped_rows": skipped_rows}
