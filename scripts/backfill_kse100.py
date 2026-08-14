#!/usr/bin/env python
"""Backfill KSE-100 index daily prices into index_prices.

One-off manual script — not scheduled. Fetches full history from PSX DPS
(``GET /timeseries/eod/KSE100``) and upserts into the database.

Usage:
    python scripts/backfill_kse100.py
    python scripts/backfill_kse100.py --dry-run
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import structlog

from app.core.config import settings
from app.core.db import async_session_factory, engine
from app.core.logging import configure_logging
from app.scrapers.psx_index import PsxIndexFetcher
from app.services.index_price_service import backfill_index_prices

_log = structlog.get_logger(__name__)
_INDEX_SYMBOL = "KSE100"


async def _run(dry_run: bool) -> None:
    log = _log.bind(index_symbol=_INDEX_SYMBOL)
    fetcher = PsxIndexFetcher()
    rows = await fetcher.fetch_eod_history(_INDEX_SYMBOL)

    if not rows:
        print("ERROR: No rows returned from PSX DPS — aborting")
        sys.exit(1)

    print(
        f"Fetched {len(rows)} rows from PSX DPS "
        f"({rows[0].date} -> {rows[-1].date})"
    )

    if dry_run:
        print(f"[dry-run] Would upsert {len(rows)} index_prices rows for {_INDEX_SYMBOL}")
        await engine.dispose()
        return

    async with async_session_factory() as db:
        async with db.begin():
            result = await backfill_index_prices(db, _INDEX_SYMBOL, rows=rows)

    min_rows = settings.SWING_MIN_ROWS
    total = int(result.get("total_rows") or 0)
    print(
        f"Done. total_rows={total}, new_rows={result.get('new_rows')}, "
        f"skipped_rows={result.get('skipped_rows')}"
    )
    if total < min_rows:
        print(
            f"WARNING: only {total} rows stored — need at least {min_rows} "
            "for swing screener relative-strength lens"
        )
    else:
        print(f"OK: {total} rows ≥ SWING_MIN_ROWS ({min_rows})")

    log.info("backfill_kse100.done", total_rows=total, min_rows=min_rows)
    await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Backfill KSE-100 index daily prices into index_prices.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and report row count without writing to the database.",
    )
    args = parser.parse_args()

    configure_logging(log_level=settings.LOG_LEVEL, log_format=settings.LOG_FORMAT)
    asyncio.run(_run(dry_run=args.dry_run))


if __name__ == "__main__":
    main()
