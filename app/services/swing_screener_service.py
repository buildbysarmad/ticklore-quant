"""Swing screener service: bulk-load prices and run the three-stage funnel."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from time import monotonic

import pandas as pd
import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.analysis.swing_screener import SwingSignal, check_volatility_band, compute_swing_signal
from app.core.config import settings
from app.models.company import Company, actively_listed
from app.models.daily_price import DailyPrice
from app.models.index_price import IndexPrice
from app.schemas.swing_screener import SwingScreenerResponse
from app.schemas.swing_screener import SwingSignal as SwingSignalSchema

_log = structlog.get_logger(__name__)


@dataclass
class _SwingCacheEntry:
    expires_at: float
    value: SwingScreenerResponse


_swing_cache: dict[str, _SwingCacheEntry] = {}


def _swing_cache_key(params: dict[str, float | int]) -> str:
    return repr(sorted(params.items()))


def clear_swing_screener_cache() -> None:
    """Drop cached swing results (e.g. after a price ingest)."""
    _swing_cache.clear()


def _price_rows_to_dataframe(rows: list[DailyPrice]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "date": r.date,
                "open": float(r.open) if r.open is not None else None,
                "high": float(r.high) if r.high is not None else None,
                "low": float(r.low) if r.low is not None else None,
                "close": float(r.close),
                "volume": float(r.volume) if r.volume is not None else 0.0,
            }
            for r in sorted(rows, key=lambda row: row.date)
        ]
    )


async def _bulk_load_prices(
    db: AsyncSession,
    company_ids: list[int],
    *,
    lookback_rows: int,
) -> dict[int, list[DailyPrice]]:
    """Bulk-fetch the latest *lookback_rows* price rows per company (window function)."""
    if not company_ids:
        return {}

    row_num = func.row_number().over(
        partition_by=DailyPrice.company_id,
        order_by=DailyPrice.date.desc(),
    ).label("rn")

    price_sub = (
        select(DailyPrice, row_num)
        .where(DailyPrice.company_id.in_(company_ids))
        .subquery()
    )
    price_alias = aliased(DailyPrice, price_sub)

    result = await db.execute(
        select(price_alias).where(price_sub.c.rn <= lookback_rows)
    )
    all_prices = result.scalars().all()

    prices_by_cid: dict[int, list[DailyPrice]] = defaultdict(list)
    for price in all_prices:
        prices_by_cid[price.company_id].append(price)

    return prices_by_cid


def _index_rows_to_dataframe(rows: list[IndexPrice]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "date": r.date,
                "open": float(r.open) if r.open is not None else None,
                "high": float(r.high) if r.high is not None else None,
                "low": float(r.low) if r.low is not None else None,
                "close": float(r.close),
                "volume": float(r.volume) if r.volume is not None else 0.0,
            }
            for r in sorted(rows, key=lambda row: row.date)
        ]
    )


async def _load_benchmark_prices(
    db: AsyncSession,
    *,
    index_symbol: str = "KSE100",
    lookback_rows: int,
    min_rows: int,
) -> pd.DataFrame | None:
    """Load benchmark index history from index_prices for relative-strength lens."""
    result = await db.execute(
        select(IndexPrice)
        .where(IndexPrice.index_symbol == index_symbol.upper())
        .order_by(IndexPrice.date.desc())
        .limit(lookback_rows)
    )
    rows = list(result.scalars().all())
    if len(rows) < min_rows:
        return None
    return _index_rows_to_dataframe(rows)


def _to_schema(signal: SwingSignal) -> SwingSignalSchema:
    return SwingSignalSchema(
        symbol=signal.symbol,
        atr_pct=signal.atr_pct,
        avg_traded_value=signal.avg_traded_value,
        avg_volume=signal.avg_volume,
        lenses=signal.lenses,
        rejection_reason=signal.rejection_reason,
    )


async def run_swing_screener(
    db: AsyncSession,
    *,
    overrides: dict | None = None,
) -> SwingScreenerResponse:
    """Run the swing screener across the actively-listed universe."""
    log = _log.bind(fn="run_swing_screener")
    params = {
        "min_avg_traded_value": settings.SWING_MIN_AVG_TRADED_VALUE,
        "min_avg_volume": settings.SWING_MIN_AVG_VOLUME,
        "min_price": settings.SWING_MIN_PRICE,
        "min_rows": settings.SWING_MIN_ROWS,
        "atr_pct_min": settings.SWING_ATR_PCT_MIN,
        "atr_pct_max": settings.SWING_ATR_PCT_MAX,
        "lookback_days": settings.SWING_LOOKBACK_DAYS,
        "volume_spike_mult": settings.SWING_VOLUME_SPIKE_MULT,
    }
    if overrides:
        params.update(overrides)

    cache_key = _swing_cache_key(params)
    now = monotonic()
    cached = _swing_cache.get(cache_key)
    if cached is not None and cached.expires_at > now:
        log.info("swing_screener.cache_hit", candidates=len(cached.value.candidates))
        return cached.value

    lookback_rows = max(300, params["min_rows"])

    company_result = await db.execute(
        select(Company).where(actively_listed()).order_by(Company.symbol)
    )
    companies = list(company_result.scalars().all())
    total_universe = len(companies)

    benchmark_df = await _load_benchmark_prices(
        db,
        index_symbol="KSE100",
        lookback_rows=lookback_rows,
        min_rows=params["min_rows"],
    )
    benchmark_available = benchmark_df is not None
    if not benchmark_available:
        log.warning(
            "swing_screener.benchmark_unavailable",
            index_symbol="KSE100",
            required_rows=params["min_rows"],
        )

    prices_by_cid = await _bulk_load_prices(
        db,
        [c.id for c in companies],
        lookback_rows=lookback_rows,
    )

    log.info(
        "swing_screener.prices_bulk_loaded",
        total_companies=total_universe,
        companies_with_prices=len(prices_by_cid),
        lookback_rows=lookback_rows,
    )

    passed_liquidity = 0
    passed_volatility = 0
    candidates: list[SwingSignal] = []

    for company in companies:
        rows = prices_by_cid.get(company.id, [])
        if not rows:
            log.warning(
                "swing_screener.gate_rejected",
                symbol=company.symbol,
                gate="NO_PRICE_DATA",
            )
            continue

        prices_df = _price_rows_to_dataframe(rows)
        signal = compute_swing_signal(
            prices_df,
            company.symbol,
            benchmark_df,
            min_avg_traded_value=params["min_avg_traded_value"],
            min_avg_volume=params["min_avg_volume"],
            min_price=params["min_price"],
            min_rows=params["min_rows"],
            atr_pct_min=params["atr_pct_min"],
            atr_pct_max=params["atr_pct_max"],
            lookback_days=params["lookback_days"],
            volume_spike_mult=params["volume_spike_mult"],
        )
        if signal is None:
            log.warning(
                "swing_screener.gate_rejected",
                symbol=company.symbol,
                gate="INSUFFICIENT_DATA",
            )
            continue

        if signal.rejection_reason is not None:
            log.warning(
                "swing_screener.gate_rejected",
                symbol=company.symbol,
                gate=signal.rejection_reason.value,
            )
            continue

        passed_liquidity += 1

        if not check_volatility_band(
            prices_df,
            atr_pct_min=params["atr_pct_min"],
            atr_pct_max=params["atr_pct_max"],
        ):
            continue

        passed_volatility += 1
        candidates.append(signal)

    candidates.sort(key=lambda s: (len(s.lenses), s.atr_pct), reverse=True)

    log.info(
        "swing_screener.complete",
        total_universe=total_universe,
        passed_liquidity=passed_liquidity,
        passed_volatility=passed_volatility,
        candidates=len(candidates),
        benchmark_available=benchmark_available,
    )

    result = SwingScreenerResponse(
        generated_at=datetime.now(timezone.utc),
        candidates=[_to_schema(s) for s in candidates],
        total_universe=total_universe,
        total_passed_liquidity_gate=passed_liquidity,
        total_passed_volatility_gate=passed_volatility,
        benchmark_available=benchmark_available,
    )

    _swing_cache[cache_key] = _SwingCacheEntry(
        expires_at=now + settings.SWING_SCREENER_CACHE_TTL_SECONDS,
        value=result,
    )
    return result
