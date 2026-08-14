"""PSX index EOD fetcher via dps.psx.com.pk timeseries endpoint.

Reuses the same official PSX Data Portal source as company EOD prices, but
indices are served from ``GET /timeseries/eod/{INDEX}`` (JSON tuples) rather
than the psxdata library's ``POST /historical`` stock path.

Response shape (confirmed against Ticklore psx-dps.provider.ts):
    {"data": [[unix_ts, close, volume, open?], ...]}
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

import httpx
import structlog

from app.core.constants import PSX_DPS_BASE_URL, PSX_INDEX_EOD_URL

_log = structlog.get_logger(__name__)

_PSX_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; TickloreQuant/1.0)",
    "Accept": "application/json",
    "Referer": f"{PSX_DPS_BASE_URL}/",
}


@dataclass(frozen=True)
class IndexOHLCVRow:
    """One day of OHLCV data for a PSX market index."""

    index_symbol: str
    date: date
    open: Decimal | None
    high: Decimal | None
    low: Decimal | None
    close: Decimal
    volume: int | None


def _safe_decimal(val: Any) -> Decimal | None:
    if val is None:
        return None
    try:
        if isinstance(val, float) and math.isnan(val):
            return None
        return Decimal(str(val))
    except Exception:
        return None


def _safe_int(val: Any) -> int | None:
    if val is None:
        return None
    try:
        if isinstance(val, float) and math.isnan(val):
            return None
        return int(val)
    except Exception:
        return None


def parse_index_eod_response(
    payload: dict[str, Any],
    *,
    index_symbol: str,
) -> list[IndexOHLCVRow]:
    """Parse a PSX DPS ``/timeseries/eod/{INDEX}`` JSON payload into rows."""
    raw_rows = payload.get("data") or []
    rows: list[IndexOHLCVRow] = []

    for entry in raw_rows:
        if not isinstance(entry, (list, tuple)) or len(entry) < 2:
            continue

        ts = entry[0]
        close_val = _safe_decimal(entry[1])
        if close_val is None or close_val <= 0:
            continue

        volume = _safe_int(entry[2]) if len(entry) > 2 else None
        open_raw = _safe_decimal(entry[3]) if len(entry) > 3 else None
        open_val = open_raw if open_raw is not None and open_raw > 0 else close_val

        try:
            row_date = datetime.fromtimestamp(int(ts), tz=timezone.utc).date()
        except (TypeError, ValueError, OSError):
            continue

        high_val = max(open_val, close_val)
        low_val = min(open_val, close_val)

        rows.append(
            IndexOHLCVRow(
                index_symbol=index_symbol.upper(),
                date=row_date,
                open=open_val,
                high=high_val,
                low=low_val,
                close=close_val,
                volume=volume,
            )
        )

    rows.sort(key=lambda row: row.date)
    return rows


class PsxIndexFetcher:
    """Fetch index EOD history from dps.psx.com.pk."""

    def __init__(self, *, timeout: float = 30.0) -> None:
        self._log = structlog.get_logger(__name__)
        self._timeout = timeout

    async def fetch_eod_history(self, index_symbol: str) -> list[IndexOHLCVRow]:
        """Fetch full available EOD history for an index symbol (e.g. KSE100)."""
        symbol = index_symbol.upper()
        url = PSX_INDEX_EOD_URL.format(index_symbol=symbol)
        log = self._log.bind(index_symbol=symbol, url=url)
        log.info("psx_index.fetch.start")

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.get(url, headers=_PSX_HEADERS)
                response.raise_for_status()
                payload = response.json()
        except Exception as exc:
            log.error("psx_index.fetch.error", error=str(exc), exc_type=type(exc).__name__)
            return []

        rows = parse_index_eod_response(payload, index_symbol=symbol)
        log.info(
            "psx_index.fetch.complete",
            rows=len(rows),
            first_date=str(rows[0].date) if rows else None,
            last_date=str(rows[-1].date) if rows else None,
        )
        return rows
