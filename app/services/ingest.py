"""Ingest service: orchestrates scraping + parsing + DB upsert."""

from __future__ import annotations

import asyncio
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

import httpx
import structlog
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.annual_fundamental import AnnualFundamental
from app.models.bank_metric import BankMetric
from app.models.company import Company
from app.models.daily_price import DailyPrice
from app.models.macro_snapshot import MacroSnapshot
from app.models.pdf_extraction_job import PdfExtractionJob
from app.models.quarterly_fundamental import QuarterlyFundamental
from app.parsers.pdf_ocr_client import extract_bank_metrics_ocr
from app.parsers.pdf_pdfplumber import BankMetricExtract, extract_bank_metrics_pdf
from app.scrapers.macro import fetch_cpi, fetch_pkr_usd, fetch_policy_rate
from app.scrapers.pkfinance import PkfinanceScraper
from app.scrapers.psx_prices import OHLCVRow, PsxPriceFetcher

_BACKFILL_YEARS = 5
_ANNUAL_FRESHNESS_DAYS = 90
_QUARTERLY_FRESHNESS_DAYS = 30

_log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class FundamentalsIngestResult:
    """Outcome of a single-symbol annual fundamentals ingest.

    Distinguishes freshness skips from genuine empty parses so callers
    (pipeline UI, scheduler) do not report "parse failed" incorrectly.
    """

    status: Literal["upserted", "skipped_fresh", "no_data"]
    upserted: int = 0


def _macro_conflict_update_set(row: dict[str, Any]) -> dict[str, Any]:
    """Build ON CONFLICT set_ for macro upserts, skipping NULL new values.

    Preserves existing DB columns when a fetcher fails and returns None.
    """
    return {col: val for col, val in row.items() if col != "snapshot_date" and val is not None}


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


def _derive_revenue_growth_yoy(records: list[dict[str, Any]]) -> None:
    """Fill revenue_growth_yoy from consecutive fiscal-year revenue when missing.

    pkfinance.info exposes earnings growth but not revenue growth. Scoring
    still expects revenue_growth_yoy, so derive it in-place from the revenue
    series: ((this_year - prior_year) / |prior_year|) * 100.
    """
    by_year: dict[int, dict[str, Any]] = {}
    for record in records:
        try:
            year = int(record["fiscal_year"])
        except (KeyError, TypeError, ValueError):
            continue
        by_year[year] = record

    for year, record in by_year.items():
        if record.get("revenue_growth_yoy") is not None:
            continue
        prior = by_year.get(year - 1)
        if prior is None:
            continue
        current_rev = _to_decimal(record.get("revenue"))
        prior_rev = _to_decimal(prior.get("revenue"))
        if current_rev is None or prior_rev is None or prior_rev == 0:
            continue
        try:
            growth = (current_rev - prior_rev) / abs(prior_rev) * Decimal("100")
            record["revenue_growth_yoy"] = growth.quantize(Decimal("0.01"))
        except (InvalidOperation, ArithmeticError):
            continue


_Q4 = Decimal("0.0001")

# Interest coverage is clamped so extreme values (tiny interest expense against a
# large profit) cannot overflow the Numeric(10,4) column. The scoring layer
# percentile-ranks and winsorizes anyway, so the clamp does not distort ranks.
_INTEREST_COVERAGE_CAP = Decimal("9999")


def _safe_quantize(value: Decimal) -> Decimal | None:
    try:
        return value.quantize(_Q4)
    except (InvalidOperation, ArithmeticError):
        return None


def _derive_total_liabilities(
    total_assets: Decimal | None, total_equity: Decimal | None
) -> Decimal | None:
    """Liabilities = Assets − Equity.

    pkfinance's "Fixed Assets M" is mapped to total_assets, so this understates
    true total assets; when the difference comes out negative (asset-light or
    cash-rich companies) we return None rather than a nonsense value.
    """
    if total_assets is None or total_equity is None:
        return None
    liabilities = total_assets - total_equity
    if liabilities < 0:
        return None
    return _safe_quantize(liabilities)


def _derive_debt_to_equity(
    long_term_debt: Decimal | None, total_equity: Decimal | None
) -> Decimal | None:
    """D/E from long-term debt only (pkfinance has no short-term debt line).

    Understates leverage for companies with heavy short-term borrowing; still
    useful as a relative ranking input across the universe.
    """
    if long_term_debt is None or total_equity is None or total_equity <= 0:
        return None
    return _safe_quantize(long_term_debt / total_equity)


def _derive_roa(
    net_profit: Decimal | None, total_assets: Decimal | None
) -> Decimal | None:
    """ROA % = net profit / assets. Assets are pkfinance fixed assets (see above)."""
    if net_profit is None or total_assets is None or total_assets <= 0:
        return None
    return _safe_quantize(net_profit / total_assets * Decimal("100"))


def _derive_interest_coverage(
    net_profit: Decimal | None,
    interest_expense: Decimal | None,
    income_tax_pct: Decimal | None,
) -> Decimal | None:
    """Interest coverage ≈ EBIT / interest expense.

    EBIT is approximated as pre-tax profit + interest expense. Pre-tax profit is
    grossed up from net profit using pkfinance's "Income Tax %" when available
    (profitable years only); for losses net profit is used as-is.
    """
    if net_profit is None or interest_expense is None or interest_expense <= 0:
        return None
    pre_tax = net_profit
    if income_tax_pct is not None and net_profit > 0 and Decimal("0") <= income_tax_pct < Decimal("100"):
        try:
            pre_tax = net_profit / (Decimal("1") - income_tax_pct / Decimal("100"))
        except (InvalidOperation, ArithmeticError):
            pre_tax = net_profit
    coverage = (pre_tax + interest_expense) / interest_expense
    coverage = max(-_INTEREST_COVERAGE_CAP, min(_INTEREST_COVERAGE_CAP, coverage))
    return _safe_quantize(coverage)


def _build_annual_row(
    record: dict[str, Any],
    company_id: int,
    scraped_at: datetime,
) -> dict[str, Any]:
    """Map a parsed annual dict to a column-value mapping for AnnualFundamental.

    The parser outputs field names matching pkfinance.info labels (e.g.
    "total_assets" from "Fixed Assets M", "total_equity" from "Net Worth M").
    Fields pkfinance does not publish directly are derived where possible
    (total_liabilities, debt_to_equity, roa, interest_coverage,
    revenue_growth_yoy); the rest (gross_profit, ev_ebitda, roce,
    current_ratio, ...) stay None rather than being faked.
    """
    total_assets = _to_decimal(record.get("total_assets"))
    total_equity = _to_decimal(record.get("total_equity"))
    long_term_debt = _to_decimal(record.get("long_term_debt"))
    net_profit = _to_decimal(record.get("net_profit"))
    interest_expense = _to_decimal(record.get("interest_expense"))
    income_tax_pct = _to_decimal(record.get("income_tax_pct"))

    return {
        "company_id": company_id,
        "fiscal_year": int(record["fiscal_year"]),
        "total_assets": total_assets,
        "total_equity": total_equity,
        "total_liabilities": _derive_total_liabilities(total_assets, total_equity),
        "long_term_debt": long_term_debt,
        "short_term_debt": None,  # not available on pkfinance.info
        "cash_equivalents": None,  # not available on pkfinance.info
        "retained_earnings": _to_decimal(record.get("retained_earnings")),
        "revenue": _to_decimal(record.get("revenue")),
        "gross_profit": None,  # not available on pkfinance.info
        "operating_profit": None,  # not available on pkfinance.info
        "net_profit": net_profit,
        "interest_expense": interest_expense,
        "tax_expense": None,  # only a tax % is published, not the amount
        "eps": _to_decimal(record.get("eps")),
        "dps": _to_decimal(record.get("dps")),
        "book_value_per_share": _to_decimal(record.get("book_value_per_share")),
        "shares_outstanding": record.get("shares_outstanding"),
        "pe_ratio": _to_decimal(record.get("pe_ratio")),
        "pb_ratio": _to_decimal(record.get("pb_ratio")),
        "ev_ebitda": None,  # not available on pkfinance.info
        "dividend_yield": _to_decimal(record.get("dividend_yield")),
        "roe": _to_decimal(record.get("roe")),
        "roce": None,  # not available on pkfinance.info
        "roa": _derive_roa(net_profit, total_assets),
        "net_margin": _to_decimal(record.get("net_margin")),
        "operating_margin": None,  # not available on pkfinance.info
        "gross_margin": None,  # not available on pkfinance.info
        "current_ratio": None,  # needs current assets/liabilities — unavailable
        "debt_to_equity": _derive_debt_to_equity(long_term_debt, total_equity),
        "interest_coverage": _derive_interest_coverage(
            net_profit, interest_expense, income_tax_pct
        ),
        "revenue_growth_yoy": _to_decimal(record.get("revenue_growth_yoy")),
        "earnings_growth_yoy": _to_decimal(record.get("earnings_growth_yoy")),
        "source": "pkfinance",
        "scraped_at": scraped_at,
    }


async def ingest_company_fundamentals(
    symbol: str,
    db: AsyncSession,
    scraper: PkfinanceScraper | None = None,
    *,
    force: bool = False,
) -> FundamentalsIngestResult:
    """Fetch and upsert annual fundamentals for *symbol* into the database.

    Looks up the company by symbol (must already exist in the companies table).
    Calls scraper.fetch_annual() which respects rate limits and the in-memory cache.
    Upserts each fiscal year record using PostgreSQL ON CONFLICT DO UPDATE.

    Skips the network fetch when the latest annual row was scraped within
    ``_ANNUAL_FRESHNESS_DAYS`` (90) unless *force* is True.

    Args:
        symbol:  PSX ticker symbol (e.g. "ENGRO").
        db:      Async SQLAlchemy session (caller owns commit/rollback).
        scraper: Optional pre-configured PkfinanceScraper. If None, a fresh
                 instance is created (loads cookies from ~/.ticklore-quant/).
        force:   Bypass DB freshness skip and always re-fetch.

    Returns:
        FundamentalsIngestResult with status upserted | skipped_fresh | no_data.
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

    # 1b. Freshness skip — avoid re-hitting pkfinance when cache is still good
    if not force:
        fresh_cutoff = datetime.now(timezone.utc) - timedelta(days=_ANNUAL_FRESHNESS_DAYS)
        latest_scraped = await db.execute(
            select(func.max(AnnualFundamental.scraped_at)).where(
                AnnualFundamental.company_id == company.id
            )
        )
        max_scraped: datetime | None = latest_scraped.scalar_one_or_none()
        if max_scraped is not None:
            if max_scraped.tzinfo is None:
                max_scraped = max_scraped.replace(tzinfo=timezone.utc)
            if max_scraped >= fresh_cutoff:
                log.info(
                    "ingest.annual.skip_fresh",
                    company_id=company.id,
                    scraped_at=max_scraped.isoformat(),
                    freshness_days=_ANNUAL_FRESHNESS_DAYS,
                )
                return FundamentalsIngestResult(status="skipped_fresh", upserted=0)

    log.info("ingest.annual.start", company_id=company.id)

    # 2. Fetch + parse via scraper
    records = await scraper.fetch_annual(symbol)
    if not records:
        log.warning("ingest.annual.no_records", symbol=symbol)
        return FundamentalsIngestResult(status="no_data", upserted=0)

    _derive_revenue_growth_yoy(records)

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
    return FundamentalsIngestResult(status="upserted", upserted=len(records))


def _build_quarterly_row(
    record: dict[str, Any],
    company_id: int,
    scraped_at: datetime,
) -> dict[str, Any]:
    """Map a parsed quarterly dict to a column-value mapping for QuarterlyFundamental.

    The pkfinance quarterly page publishes per-share and profitability lines but
    no revenue or margin rows, so those columns stay None.
    """
    return {
        "company_id": company_id,
        "fiscal_year": int(record["fiscal_year"]),
        "quarter": int(record["quarter"]),
        "revenue": None,  # not on pkfinance quarterly page
        "net_profit": _to_decimal(record.get("net_profit")),
        "eps": _to_decimal(record.get("eps")),
        "gross_margin": None,
        "operating_margin": None,
        "net_margin": None,
        "revenue_growth_qoq": None,
        "earnings_growth_qoq": _to_decimal(record.get("earnings_growth_qoq")),
        "source": "pkfinance",
        "scraped_at": scraped_at,
    }


async def ingest_company_quarterly(
    symbol: str,
    db: AsyncSession,
    scraper: PkfinanceScraper | None = None,
    *,
    force: bool = False,
) -> FundamentalsIngestResult:
    """Fetch and upsert quarterly fundamentals for *symbol* into the database.

    Mirrors ingest_company_fundamentals but targets the quarterly page and the
    quarterly_fundamentals table. Skips the network fetch when the latest
    quarterly row was scraped within ``_QUARTERLY_FRESHNESS_DAYS`` (30) unless
    *force* is True.

    Returns:
        FundamentalsIngestResult with status upserted | skipped_fresh | no_data.
    """
    log = _log.bind(symbol=symbol)

    if scraper is None:
        scraper = PkfinanceScraper()

    result = await db.execute(select(Company).where(Company.symbol == symbol))
    company: Company | None = result.scalar_one_or_none()
    if company is None:
        log.error("ingest.quarterly.company_not_found", symbol=symbol)
        raise ValueError(f"Company with symbol '{symbol}' not found in the database.")

    if not force:
        fresh_cutoff = datetime.now(timezone.utc) - timedelta(days=_QUARTERLY_FRESHNESS_DAYS)
        latest_scraped = await db.execute(
            select(func.max(QuarterlyFundamental.scraped_at)).where(
                QuarterlyFundamental.company_id == company.id
            )
        )
        max_scraped: datetime | None = latest_scraped.scalar_one_or_none()
        if max_scraped is not None:
            if max_scraped.tzinfo is None:
                max_scraped = max_scraped.replace(tzinfo=timezone.utc)
            if max_scraped >= fresh_cutoff:
                log.info(
                    "ingest.quarterly.skip_fresh",
                    company_id=company.id,
                    scraped_at=max_scraped.isoformat(),
                    freshness_days=_QUARTERLY_FRESHNESS_DAYS,
                )
                return FundamentalsIngestResult(status="skipped_fresh", upserted=0)

    log.info("ingest.quarterly.start", company_id=company.id)

    records = await scraper.fetch_quarterly(symbol)
    if not records:
        log.warning("ingest.quarterly.no_records", symbol=symbol)
        return FundamentalsIngestResult(status="no_data", upserted=0)

    scraped_at = datetime.now(timezone.utc)
    for record in records:
        row = _build_quarterly_row(record, company.id, scraped_at)
        stmt = pg_insert(QuarterlyFundamental).values(**row)
        stmt = stmt.on_conflict_do_update(
            constraint="uq_qtr_fund_company_fiscal_qtr",
            set_={
                col: stmt.excluded[col]
                for col in row
                if col not in {"company_id", "fiscal_year", "quarter"}
            },
        )
        await db.execute(stmt)

    await db.flush()
    log.info(
        "ingest.quarterly.complete",
        company_id=company.id,
        upserted=len(records),
        quarters=[(r.get("fiscal_year"), r.get("quarter")) for r in records],
    )
    return FundamentalsIngestResult(status="upserted", upserted=len(records))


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
        date_range=f"{start_date} -> {end_date}",
    )
    return {"new_rows": new_rows, "skipped_rows": skipped_rows}


async def ingest_macro(db: AsyncSession) -> None:
    """Fetch all macro indicators concurrently and upsert to macro_snapshots.

    Runs fetch_policy_rate(), fetch_cpi(), and fetch_pkr_usd() concurrently.
    If any fetcher raises an exception it is logged and the remaining results
    are still persisted.  A partial row (some columns NULL) is always upserted
    so that the snapshot_date slot is filled and partially-available data is not
    lost.  Keyed on today's date via ON CONFLICT on snapshot_date.

    Args:
        db: Async SQLAlchemy session. Caller owns commit/rollback.
    """
    log = _log.bind(function="ingest_macro")
    today = date.today()
    log.info("ingest.macro.start", snapshot_date=str(today))

    rate_result, cpi_result, fx_result = await asyncio.gather(
        fetch_policy_rate(),
        fetch_cpi(),
        fetch_pkr_usd(),
        return_exceptions=True,
    )

    sbp_rate: Decimal | None = None
    cpi_yoy: Decimal | None = None
    cpi_mom: Decimal | None = None
    pkr_usd_val: Decimal | None = None

    if isinstance(rate_result, Exception):
        log.error("ingest.macro.policy_rate_failed", error=str(rate_result))
    else:
        sbp_rate = rate_result.rate
        log.info("ingest.macro.policy_rate_ok", rate=str(sbp_rate))

    if isinstance(cpi_result, Exception):
        log.error("ingest.macro.cpi_failed", error=str(cpi_result))
    else:
        cpi_yoy = cpi_result.cpi_yoy
        cpi_mom = cpi_result.cpi_mom
        log.info("ingest.macro.cpi_ok", yoy=str(cpi_yoy), mom=str(cpi_mom))

    if isinstance(fx_result, Exception):
        log.error("ingest.macro.fx_failed", error=str(fx_result))
    elif fx_result is None:
        log.warning("ingest.macro.fx_returned_none")
    else:
        pkr_usd_val = fx_result.pkr_per_usd
        log.info("ingest.macro.fx_ok", pkr_usd=str(pkr_usd_val))

    row: dict[str, Any] = {
        "snapshot_date": today,
        "sbp_policy_rate": sbp_rate,
        "cpi_yoy": cpi_yoy,
        "cpi_mom": cpi_mom,
        "pkr_usd": pkr_usd_val,
    }

    update_set = _macro_conflict_update_set(row)
    stmt = pg_insert(MacroSnapshot).values(**row)
    if update_set:
        stmt = stmt.on_conflict_do_update(
            constraint="uq_macro_snapshots_snapshot_date",
            set_={col: stmt.excluded[col] for col in update_set},
        )
    else:
        # All fetchers failed — still insert the date slot; on conflict do nothing
        stmt = stmt.on_conflict_do_nothing(
            constraint="uq_macro_snapshots_snapshot_date",
        )
    await db.execute(stmt)
    await db.flush()

    log.info(
        "ingest.macro.complete",
        snapshot_date=str(today),
        sbp_rate=str(sbp_rate),
        cpi_yoy=str(cpi_yoy),
        pkr_usd=str(pkr_usd_val),
        updated_cols=list(update_set.keys()),
    )


async def upsert_pkr_usd(db: AsyncSession, pkr_per_usd: Decimal) -> dict[str, Any]:
    """Upsert today's PKR/USD rate, copying forward SBP/CPI from the prior row.

    Prevents a PKR-only daily insert from becoming the "latest" macro snapshot
    with blank policy rate and CPI columns.
    """
    today = date.today()
    prior_result = await db.execute(
        select(MacroSnapshot)
        .where(MacroSnapshot.snapshot_date < today)
        .order_by(MacroSnapshot.snapshot_date.desc())
        .limit(1)
    )
    prior: MacroSnapshot | None = prior_result.scalar_one_or_none()

    # Also check today's existing row so we don't wipe SBP/CPI on re-run
    today_result = await db.execute(
        select(MacroSnapshot).where(MacroSnapshot.snapshot_date == today)
    )
    today_row: MacroSnapshot | None = today_result.scalar_one_or_none()

    def _carry(attr: str) -> Any:
        if today_row is not None:
            val = getattr(today_row, attr)
            if val is not None:
                return val
        if prior is not None:
            return getattr(prior, attr)
        return None

    row: dict[str, Any] = {
        "snapshot_date": today,
        "sbp_policy_rate": _carry("sbp_policy_rate"),
        "cpi_yoy": _carry("cpi_yoy"),
        "cpi_mom": _carry("cpi_mom"),
        "pkr_usd": pkr_per_usd,
    }

    update_set = _macro_conflict_update_set(row)
    stmt = pg_insert(MacroSnapshot).values(**row)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_macro_snapshots_snapshot_date",
        set_={col: stmt.excluded[col] for col in update_set},
    )
    await db.execute(stmt)
    await db.flush()
    return row


async def ingest_bank_pdf(
    symbol: str,
    fiscal_year: int,
    db: AsyncSession,
    *,
    pdf_url: str,
    force: bool = False,
) -> None:
    """Download a bank annual report PDF, extract metrics, and upsert to DB.

    Orchestration flow:
    1. Look up company (must already exist).
    2. Create or update a ``pdf_extraction_jobs`` row (idempotent).
    3. Skip if status=``done`` and *force* is False.
    4. Download the PDF to a temporary file.
    5. Try pdfplumber primary parser.
    6. If pdfplumber returns None, try OCR fallback.
    7. On success: upsert to ``bank_metrics``, mark job ``done``.
    8. On both failures: mark job ``failed`` and log full context.

    Args:
        symbol:      PSX ticker symbol (e.g. "HBL").
        fiscal_year: Fiscal year the report covers.
        db:          Async SQLAlchemy session (caller owns commit/rollback).
        pdf_url:     Publicly accessible URL of the annual report PDF.
        force:       Re-process even if a ``done`` job already exists.

    Raises:
        ValueError: If the company symbol is not found in the database.
    """
    log = _log.bind(symbol=symbol, fiscal_year=fiscal_year, pdf_url=pdf_url)

    # 1. Resolve company
    company_result = await db.execute(select(Company).where(Company.symbol == symbol))
    company: Company | None = company_result.scalar_one_or_none()
    if company is None:
        log.error("ingest.bank_pdf.company_not_found")
        raise ValueError(f"Company with symbol '{symbol}' not found in the database.")

    # 2. Create or fetch the extraction job row
    now = datetime.now(timezone.utc)
    job_result = await db.execute(
        select(PdfExtractionJob).where(
            PdfExtractionJob.company_id == company.id,
            PdfExtractionJob.fiscal_year == fiscal_year,
        )
    )
    job: PdfExtractionJob | None = job_result.scalar_one_or_none()

    if job is None:
        job = PdfExtractionJob(
            company_id=company.id,
            fiscal_year=fiscal_year,
            pdf_url=pdf_url,
            status="pending",
            attempts=0,
        )
        db.add(job)
        await db.flush()
        log.info("ingest.bank_pdf.job_created", job_id=job.id)
    else:
        log.info("ingest.bank_pdf.job_found", job_id=job.id, status=job.status)

    # 3. Idempotency guard
    if job.status == "done" and not force:
        log.info("ingest.bank_pdf.already_done", job_id=job.id)
        return

    # 3b. Max attempts guard — stop retrying after 5 failures
    _MAX_PDF_ATTEMPTS = 5
    if (job.attempts or 0) >= _MAX_PDF_ATTEMPTS and job.status == "failed":
        log.warning(
            "ingest.bank_pdf.max_attempts_exceeded",
            job_id=job.id,
            attempts=job.attempts,
        )
        return

    # 3c. Stale processing guard — reset jobs stuck in processing for >2 hours
    _STALE_PROCESSING_HOURS = 2
    if job.status == "processing" and job.last_attempted_at:
        stuck_duration = now - job.last_attempted_at
        if stuck_duration < timedelta(hours=_STALE_PROCESSING_HOURS):
            log.info(
                "ingest.bank_pdf.already_processing",
                job_id=job.id,
                started_ago=str(stuck_duration),
            )
            return
        log.warning(
            "ingest.bank_pdf.stale_processing_reset",
            job_id=job.id,
            stuck_hours=round(stuck_duration.total_seconds() / 3600, 1),
        )

    # 4. Transition to processing
    job.status = "processing"
    job.attempts = (job.attempts or 0) + 1
    job.last_attempted_at = now
    job.error_message = None
    await db.flush()

    extract: BankMetricExtract | None = None
    parser_used: str | None = None

    try:
        # 5. Download PDF to a temp file
        log.info("ingest.bank_pdf.downloading")
        try:
            async with httpx.AsyncClient(
                follow_redirects=True,
                timeout=httpx.Timeout(60.0),
                headers={
                    "User-Agent": "Mozilla/5.0 (compatible; ticklore-quant/1.0)",
                    "Accept": "application/pdf,*/*",
                },
            ) as http_client:
                response = await http_client.get(pdf_url)
                response.raise_for_status()
                pdf_bytes = response.content
        except (httpx.HTTPStatusError, httpx.RequestError) as exc:
            log.error("ingest.bank_pdf.download_failed", error=str(exc))
            job.status = "failed"
            job.error_message = f"Download failed: {exc}"
            await db.flush()
            return

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(pdf_bytes)
            tmp_path = tmp.name

        try:
            # 6a. Try pdfplumber
            log.info("ingest.bank_pdf.trying_pdfplumber", tmp_path=tmp_path)
            extract = extract_bank_metrics_pdf(tmp_path, symbol, fiscal_year)

            if extract is not None:
                parser_used = "pdfplumber"
                log.info("ingest.bank_pdf.pdfplumber_success")
            else:
                # 6b. OCR fallback
                log.info("ingest.bank_pdf.pdfplumber_returned_none_trying_ocr")
                job.status = "ocr_fallback"
                await db.flush()

                extract = await extract_bank_metrics_ocr(pdf_url, symbol, fiscal_year)
                if extract is not None:
                    parser_used = "ocr"
                    log.info("ingest.bank_pdf.ocr_success")
        finally:
            Path(tmp_path).unlink(missing_ok=True)

    except Exception as exc:
        log.error("ingest.bank_pdf.unexpected_error", error=str(exc))
        job.status = "failed"
        job.error_message = f"Unexpected error: {exc}"
        await db.flush()
        return

    if extract is None:
        log.error("ingest.bank_pdf.both_parsers_failed")
        job.status = "failed"
        job.error_message = "Both pdfplumber and OCR parsers returned None."
        await db.flush()
        return

    from app.services.bank_pdf_pipeline import is_acceptable_bank_extract

    acceptable, reject_reason = is_acceptable_bank_extract(extract)
    if not acceptable:
        log.warning(
            "ingest.bank_pdf.quality_rejected",
            reason=reject_reason,
            nim=extract.nim,
            npl_ratio=extract.npl_ratio,
            car=extract.car,
            casa_ratio=extract.casa_ratio,
        )
        job.status = "failed"
        job.error_message = f"Quality gate: {reject_reason}"
        await db.flush()
        return

    # 7. Upsert to bank_metrics
    extracted_at = datetime.now(timezone.utc)
    bank_row: dict[str, Any] = {
        "company_id": company.id,
        "fiscal_year": fiscal_year,
        "nim": extract.nim,
        "nii": extract.nii,
        "cost_to_income": extract.cost_to_income,
        "npl_ratio": extract.npl_ratio,
        "provision_coverage": None,  # not extracted from BPRD layout in this pass
        "car": extract.car,
        "casa_ratio": extract.casa_ratio,
        "advances": extract.advances,
        "deposits": extract.deposits,
        "source": extract.source,
        "pdf_url": pdf_url,
        "extracted_at": extracted_at,
    }

    stmt = pg_insert(BankMetric).values(**bank_row)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_bank_metrics_company_fiscal",
        set_={col: stmt.excluded[col] for col in bank_row if col not in {"company_id", "fiscal_year"}},
    )
    await db.execute(stmt)

    # 8. Mark job done
    job.status = "done"
    job.parser_used = parser_used
    job.completed_at = extracted_at
    job.error_message = None
    await db.flush()

    log.info(
        "ingest.bank_pdf.complete",
        company_id=company.id,
        fiscal_year=fiscal_year,
        parser=parser_used,
    )


async def get_latest_macro(db: AsyncSession) -> MacroSnapshot | None:
    """Return the most recent MacroSnapshot row, or None if the table is empty.

    Used by the scoring engine to apply the macro adjustment factor.

    Args:
        db: Async SQLAlchemy session.
    """
    result = await db.execute(
        select(MacroSnapshot).order_by(MacroSnapshot.snapshot_date.desc()).limit(1)
    )
    return result.scalar_one_or_none()
