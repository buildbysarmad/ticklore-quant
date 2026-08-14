"""Index price persistence: fetch from PSX DPS and upsert to index_prices."""

from __future__ import annotations

import structlog
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.index_price import IndexPrice
from app.scrapers.psx_index import IndexOHLCVRow, PsxIndexFetcher

_log = structlog.get_logger(__name__)


async def upsert_index_prices(
    db: AsyncSession,
    rows: list[IndexOHLCVRow],
) -> dict[str, int]:
    """Bulk-insert index price rows, ignoring duplicates."""
    if not rows:
        return {"new_rows": 0, "skipped_rows": 0}

    values = [
        {
            "index_symbol": row.index_symbol,
            "date": row.date,
            "open": row.open,
            "high": row.high,
            "low": row.low,
            "close": row.close,
            "volume": row.volume,
        }
        for row in rows
    ]
    stmt = pg_insert(IndexPrice).values(values)
    stmt = stmt.on_conflict_do_nothing(constraint="uq_index_prices_symbol_date")
    result = await db.execute(stmt)
    await db.flush()

    new_rows = result.rowcount if result.rowcount is not None else len(rows)
    return {"new_rows": new_rows, "skipped_rows": len(rows) - new_rows}


async def backfill_index_prices(
    db: AsyncSession,
    index_symbol: str,
    *,
    fetcher: PsxIndexFetcher | None = None,
    rows: list[IndexOHLCVRow] | None = None,
) -> dict[str, int | str | None]:
    """Fetch (or accept pre-fetched) PSX index history and upsert into index_prices."""
    log = _log.bind(index_symbol=index_symbol.upper(), fn="backfill_index_prices")
    if rows is None:
        if fetcher is None:
            fetcher = PsxIndexFetcher()
        rows = await fetcher.fetch_eod_history(index_symbol)
    if not rows:
        log.warning("index_price.backfill.no_rows")
        return {"new_rows": 0, "skipped_rows": 0, "total_rows": 0}

    counts = await upsert_index_prices(db, rows)

    total_result = await db.execute(
        select(func.count())
        .select_from(IndexPrice)
        .where(IndexPrice.index_symbol == index_symbol.upper())
    )
    total_rows = int(total_result.scalar_one())

    log.info(
        "index_price.backfill.complete",
        fetched=len(rows),
        first_date=str(rows[0].date),
        last_date=str(rows[-1].date),
        total_rows=total_rows,
        **counts,
    )
    return {
        **counts,
        "total_rows": total_rows,
        "first_date": str(rows[0].date),
        "last_date": str(rows[-1].date),
    }
