from __future__ import annotations

import asyncio
import time
from zoneinfo import ZoneInfo

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select

from app.core.config import settings
from app.core.db import async_session_factory
from app.models.company import Company, actively_listed
from app.scrapers.macro import fetch_pkr_usd
from app.scrapers.pkfinance import PkfinanceScraper
from app.services.bank_pdf_pipeline import run_bank_pdf_pipeline
from app.services.ingest import (
    ingest_company_fundamentals,
    ingest_company_quarterly,
    ingest_macro,
    ingest_prices,
    upsert_pkr_usd,
)
from app.services.score_service import run_full_scoring

_PKT = ZoneInfo("Asia/Karachi")
_log = structlog.get_logger(__name__)


async def ingest_daily_prices() -> None:
    log = _log.bind(job="ingest_daily_prices")
    start = time.monotonic()
    log.info("scheduler.prices.start")

    async with async_session_factory() as db:
        result = await db.execute(select(Company).where(actively_listed()))
        companies = result.scalars().all()

    symbols = [c.symbol for c in companies]
    log.info("scheduler.prices.companies_loaded", count=len(symbols))

    sem = asyncio.Semaphore(5)

    async def _ingest_one(symbol: str) -> None:
        async with sem:
            try:
                async with async_session_factory() as db:
                    counts = await ingest_prices(symbol, db)
                    await db.commit()
                log.info("scheduler.prices.symbol_done", symbol=symbol, new_rows=counts["new_rows"])
            except Exception as exc:
                log.error("scheduler.prices.symbol_failed", symbol=symbol, error=str(exc))

    await asyncio.gather(*[_ingest_one(s) for s in symbols])
    log.info("scheduler.prices.complete", duration_seconds=round(time.monotonic() - start, 2))

    # Re-score so technical layer / signals track daily prices (not just Saturday)
    log.info("scheduler.prices.rescore_start")
    try:
        async with async_session_factory() as db:
            results = await run_full_scoring(db)
            await db.commit()
        buys = sum(1 for r in results if r.signal == "BUY")
        holds = sum(1 for r in results if r.signal == "HOLD")
        sells = sum(1 for r in results if r.signal == "SELL")
        log.info(
            "scheduler.prices.rescore_complete",
            total=len(results),
            buys=buys,
            holds=holds,
            sells=sells,
            duration_seconds=round(time.monotonic() - start, 2),
        )
    except Exception as exc:
        log.error("scheduler.prices.rescore_failed", error=str(exc))


async def refresh_pkr_usd() -> None:
    log = _log.bind(job="refresh_pkr_usd")
    log.info("scheduler.pkr_usd.start")
    try:
        fx = await fetch_pkr_usd()
    except Exception as exc:
        log.error("scheduler.pkr_usd.fetch_failed", error=str(exc))
        return
    if fx is None:
        log.warning("scheduler.pkr_usd.fetch_returned_none")
        return

    async with async_session_factory() as db:
        row = await upsert_pkr_usd(db, fx.pkr_per_usd)
        await db.commit()
    log.info(
        "scheduler.pkr_usd.complete",
        pkr_usd=str(fx.pkr_per_usd),
        sbp_policy_rate=str(row.get("sbp_policy_rate")),
        cpi_yoy=str(row.get("cpi_yoy")),
    )


async def refresh_macro() -> None:
    log = _log.bind(job="refresh_macro")
    log.info("scheduler.macro.start")
    try:
        async with async_session_factory() as db:
            await ingest_macro(db)
            await db.commit()
        log.info("scheduler.macro.complete")
    except Exception as exc:
        log.error("scheduler.macro.failed", error=str(exc))


async def ingest_fundamentals() -> None:
    log = _log.bind(job="ingest_fundamentals")
    start = time.monotonic()
    log.info("scheduler.fundamentals.start")

    async with async_session_factory() as db:
        result = await db.execute(select(Company).where(actively_listed()))
        companies = result.scalars().all()

    symbols = [c.symbol for c in companies]
    log.info("scheduler.fundamentals.companies_loaded", count=len(symbols))

    # One scraper instance for the whole run — preserves session + in-memory TTL cache
    scraper = PkfinanceScraper()
    skipped_fresh = 0
    no_data = 0
    upserted_total = 0

    for i, symbol in enumerate(symbols):
        try:
            async with async_session_factory() as db:
                outcome = await ingest_company_fundamentals(symbol, db, scraper=scraper)
                await db.commit()
            try:
                async with async_session_factory() as db:
                    await ingest_company_quarterly(symbol, db, scraper=scraper)
                    await db.commit()
            except Exception as exc:
                log.warning(
                    "scheduler.fundamentals.quarterly_failed", symbol=symbol, error=str(exc)
                )
            if outcome.status == "skipped_fresh":
                skipped_fresh += 1
                log.info(
                    "scheduler.fundamentals.symbol_skipped_fresh",
                    symbol=symbol,
                    progress=f"{i+1}/{len(symbols)}",
                )
            elif outcome.status == "no_data":
                no_data += 1
                log.info(
                    "scheduler.fundamentals.symbol_no_data",
                    symbol=symbol,
                    progress=f"{i+1}/{len(symbols)}",
                )
            else:
                upserted_total += outcome.upserted
                log.info(
                    "scheduler.fundamentals.symbol_done",
                    symbol=symbol,
                    upserted=outcome.upserted,
                    progress=f"{i+1}/{len(symbols)}",
                )
        except Exception as exc:
            log.error("scheduler.fundamentals.symbol_failed", symbol=symbol, error=str(exc))
        if i < len(symbols) - 1:
            await asyncio.sleep(settings.SCRAPER_RATE_LIMIT_SECONDS)

    log.info(
        "scheduler.fundamentals.complete",
        duration_seconds=round(time.monotonic() - start, 2),
        upserted_total=upserted_total,
        skipped_fresh=skipped_fresh,
        no_data=no_data,
    )


async def run_scoring() -> None:
    log = _log.bind(job="run_scoring")
    log.info("scheduler.scoring.start")
    try:
        async with async_session_factory() as db:
            results = await run_full_scoring(db)
            await db.commit()
        buys = sum(1 for r in results if r.signal == "BUY")
        holds = sum(1 for r in results if r.signal == "HOLD")
        sells = sum(1 for r in results if r.signal == "SELL")
        log.info(
            "scheduler.scoring.complete",
            total=len(results),
            buys=buys,
            holds=holds,
            sells=sells,
        )
    except Exception as exc:
        log.error("scheduler.scoring.failed", error=str(exc))


async def extract_bank_pdfs() -> None:
    log = _log.bind(job="extract_bank_pdfs")
    log.info("scheduler.bank_pdfs.start")

    try:
        async with async_session_factory() as db:
            discovery, extraction = await run_bank_pdf_pipeline(db)
            await db.commit()
        log.info(
            "scheduler.bank_pdfs.complete",
            banks_checked=discovery.banks_checked,
            queued=discovery.queued,
            already_done=discovery.already_done,
            no_listings=discovery.no_listings,
            errors=discovery.errors,
            processed=extraction.processed,
            succeeded=extraction.succeeded,
            failed=extraction.failed,
            skipped=extraction.skipped,
        )
    except Exception as exc:
        log.error("scheduler.bank_pdfs.failed", error=str(exc))


def create_scheduler() -> AsyncIOScheduler:
    """Create and configure the APScheduler AsyncIOScheduler with all 6 jobs."""
    scheduler = AsyncIOScheduler()

    scheduler.add_job(
        ingest_daily_prices,
        trigger=CronTrigger(day_of_week="mon-fri", hour=16, minute=0, timezone=_PKT),
        id="ingest_daily_prices",
        name="Daily Price Ingest",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        refresh_pkr_usd,
        trigger=CronTrigger(hour=9, minute=0, timezone=_PKT),
        id="refresh_pkr_usd",
        name="PKR/USD Rate Refresh",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        refresh_macro,
        trigger=CronTrigger(day=1, hour=8, minute=0, timezone=_PKT),
        id="refresh_macro",
        name="Macro Data Refresh",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=7200,
    )
    scheduler.add_job(
        ingest_fundamentals,
        trigger=CronTrigger(day_of_week="sat", hour=2, minute=0, timezone=_PKT),
        id="ingest_fundamentals",
        name="Fundamental Ingest",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=7200,
    )
    scheduler.add_job(
        run_scoring,
        trigger=CronTrigger(day_of_week="sat", hour=6, minute=0, timezone=_PKT),
        id="run_scoring",
        name="Full Rescore",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        extract_bank_pdfs,
        trigger=CronTrigger(day_of_week="sat", hour=4, minute=0, timezone=_PKT),
        id="extract_bank_pdfs",
        name="Bank PDF Extraction",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=7200,
    )

    return scheduler
