#!/usr/bin/env python
"""Backfill EOD price data for all active companies in the database.

Iterates over every active company, queries the DB for the latest stored
date, and fetches only the missing range from PSX (delta-fetch). Progress
is printed to stdout; errors are logged and do not abort the run.

Usage:
    python scripts/backfill_prices.py
    python scripts/backfill_prices.py --dry-run
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import date
from pathlib import Path

# Make the project root importable when running the script directly.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import structlog
from sqlalchemy import func, select

from app.core.config import settings
from app.core.db import async_session_factory, engine
from app.core.logging import configure_logging
from app.models.company import Company
from app.models.daily_price import DailyPrice
from app.scrapers.psx_prices import PsxPriceFetcher
from app.services.ingest import ingest_prices

_RATE_LIMIT_SECONDS = 1  # minimum sleep between symbols


async def _get_companies() -> list[Company]:
    """Return all active companies ordered by symbol."""
    async with async_session_factory() as db:
        result = await db.execute(
            select(Company)
            .where(Company.is_active == True)  # noqa: E712
            .order_by(Company.symbol)
        )
        return list(result.scalars().all())


async def _get_latest_date(company_id: int) -> date | None:
    """Return the most recent date in daily_prices for *company_id*, or None."""
    async with async_session_factory() as db:
        result = await db.execute(
            select(func.max(DailyPrice.date)).where(
                DailyPrice.company_id == company_id
            )
        )
        return result.scalar_one_or_none()


async def _run(dry_run: bool) -> None:
    log = structlog.get_logger(__name__)

    companies = await _get_companies()
    if not companies:
        print("No active companies found in the database.", file=sys.stderr)
        return

    total = len(companies)
    fetcher = PsxPriceFetcher()
    today = date.today()

    for idx, company in enumerate(companies, start=1):
        prefix = f"[{idx}/{total}]"

        if dry_run:
            latest = await _get_latest_date(company.id)
            if latest is None:
                from datetime import timedelta

                backfill_start = today - timedelta(days=365 * 5)
                print(
                    f"{prefix} {company.symbol} — would backfill "
                    f"{backfill_start} → {today} (no existing data)"
                )
            elif latest >= today:
                print(f"{prefix} {company.symbol} — already up to date ({latest})")
            else:
                from datetime import timedelta

                fetch_start = latest + timedelta(days=1)
                print(
                    f"{prefix} {company.symbol} — would fetch "
                    f"{fetch_start} → {today} (latest in DB: {latest})"
                )
            continue

        try:
            async with async_session_factory() as db:
                async with db.begin():
                    stats = await ingest_prices(
                        company.symbol, db, fetcher=fetcher, end_date=today
                    )
            print(
                f"{prefix} {company.symbol} — "
                f"{stats['new_rows']} rows inserted, "
                f"{stats['skipped_rows']} skipped"
            )
        except Exception as exc:
            log.error(
                "backfill.symbol_error",
                symbol=company.symbol,
                error=str(exc),
            )
            print(f"{prefix} {company.symbol} — ERROR: {exc}", file=sys.stderr)

        if idx < total:
            await asyncio.sleep(_RATE_LIMIT_SECONDS)

    await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Backfill PSX EOD price data for all active companies."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be fetched without writing any data.",
    )
    args = parser.parse_args()

    configure_logging(
        log_level=settings.LOG_LEVEL,
        log_format=settings.LOG_FORMAT,
    )

    asyncio.run(_run(dry_run=args.dry_run))


if __name__ == "__main__":
    main()
