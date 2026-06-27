"""PSX EOD price data fetcher using the psxdata library.

psxdata is a synchronous library. All calls are run in a thread pool
via asyncio.to_thread so the event loop is never blocked.
"""

from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import structlog

_log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class OHLCVRow:
    """One day of OHLCV price data for a single PSX symbol."""

    symbol: str
    date: date
    open: Decimal | None
    high: Decimal | None
    low: Decimal | None
    close: Decimal
    volume: int | None


def _safe_decimal(val: Any) -> Decimal | None:
    """Convert *val* to Decimal, returning None for NaN / None / unparseable values."""
    if val is None:
        return None
    try:
        if isinstance(val, float) and math.isnan(val):
            return None
        return Decimal(str(val))
    except Exception:
        return None


def _safe_int(val: Any) -> int | None:
    """Convert *val* to int, returning None for NaN / None / unparseable values."""
    if val is None:
        return None
    try:
        if isinstance(val, float) and math.isnan(val):
            return None
        return int(val)
    except Exception:
        return None


class PsxPriceFetcher:
    """Fetches EOD OHLCV history from PSX via the psxdata library.

    The psxdata PSXClient is instantiated lazily on first use to avoid
    disk-cache initialisation at import time. All synchronous psxdata calls
    are offloaded to a thread pool via asyncio.to_thread.
    """

    def __init__(self) -> None:
        self._log = structlog.get_logger(__name__)
        self._client: Any | None = None

    def _get_client(self) -> Any:
        """Lazy-initialise PSXClient (thread-safe; only called inside to_thread)."""
        if self._client is None:
            from psxdata import PSXClient  # noqa: PLC0415

            self._client = PSXClient()
        return self._client

    async def fetch_eod_history(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
    ) -> list[OHLCVRow]:
        """Fetch EOD OHLCV data for *symbol* in the closed interval [start_date, end_date].

        Wraps the synchronous psxdata call in asyncio.to_thread so the event
        loop is not blocked. On any psxdata or network exception the error is
        logged and an empty list is returned — the caller's ingest loop must
        not crash if a single symbol fails.

        Args:
            symbol:     PSX ticker, e.g. "ENGRO".
            start_date: First date to include (inclusive).
            end_date:   Last date to include (inclusive).

        Returns:
            List of OHLCVRow sorted by date ascending (as returned by psxdata).
            Empty list if no data is available or on any error.
        """
        log = self._log.bind(
            symbol=symbol, start=str(start_date), end=str(end_date)
        )
        log.info("psx_prices.fetch.start")

        try:
            df = await asyncio.to_thread(
                self._get_client().stocks,
                symbol.upper(),
                str(start_date),
                str(end_date),
            )
        except Exception as exc:
            try:
                from psxdata.exceptions import PSXDataError  # noqa: PLC0415

                is_library_exc = isinstance(exc, PSXDataError)
            except ImportError:
                is_library_exc = False

            if is_library_exc:
                log.error(
                    "psx_prices.fetch.library_error",
                    error=str(exc),
                    exc_type=type(exc).__name__,
                )
            else:
                log.error("psx_prices.fetch.unexpected_error", error=str(exc))
            return []

        if df is None or df.empty:
            log.info("psx_prices.fetch.no_data")
            return []

        rows: list[OHLCVRow] = []
        for _, row in df.iterrows():
            # Convert pandas Timestamp → Python date
            raw_date = row["date"]
            if hasattr(raw_date, "date") and callable(raw_date.date):
                row_date: date = raw_date.date()
            elif isinstance(raw_date, date):
                row_date = raw_date
            else:
                try:
                    from datetime import datetime as _dt  # noqa: PLC0415

                    row_date = _dt.strptime(str(raw_date), "%Y-%m-%d").date()
                except Exception:
                    log.warning("psx_prices.fetch.invalid_date", raw=str(raw_date))
                    continue

            close_val = _safe_decimal(row.get("close"))
            if close_val is None:
                log.warning("psx_prices.fetch.missing_close", date=str(row_date))
                continue

            rows.append(
                OHLCVRow(
                    symbol=symbol.upper(),
                    date=row_date,
                    open=_safe_decimal(row.get("open")),
                    high=_safe_decimal(row.get("high")),
                    low=_safe_decimal(row.get("low")),
                    close=close_val,
                    volume=_safe_int(row.get("volume")),
                )
            )

        log.info("psx_prices.fetch.complete", rows=len(rows))
        return rows
