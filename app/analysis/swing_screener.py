"""Swing-trading screener: liquidity gate → volatility band → setup-lens tagging.

Pure pandas/numpy analysis with no DB access.  Mirrors technical.py structure.
Anchored VWAP is intentionally omitted — it requires a subjective anchor point
(earnings date, swing low) that does not fit an automated scorer.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

import pandas as pd
import structlog

from app.analysis.technical import (
    _atr,
    _macd,
    _obv,
    _rsi,
    _safe_float,
    _sma,
)

_log = structlog.get_logger(__name__)

_AVG_WINDOW: int = 20


class SwingRejectionReason(str, enum.Enum):
    """Machine-readable reason a symbol failed the liquidity/hygiene gate."""

    ILLIQUID_VALUE = "ILLIQUID_VALUE"
    ILLIQUID_VOLUME = "ILLIQUID_VOLUME"
    BELOW_PRICE_FLOOR = "BELOW_PRICE_FLOOR"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class SwingLens(str, enum.Enum):
    """Setup lens tags — not mutually exclusive; all firing lenses are returned."""

    MOMENTUM_BREAKOUT = "MOMENTUM_BREAKOUT"
    PULLBACK_UPTREND = "PULLBACK_UPTREND"
    RELATIVE_STRENGTH = "RELATIVE_STRENGTH"


@dataclass
class SwingSignal:
    """Result of the three-stage swing screener pipeline for one symbol."""

    symbol: str
    atr_pct: float
    avg_traded_value: float
    avg_volume: float
    lenses: list[SwingLens]
    rejection_reason: SwingRejectionReason | None = None


def _prepare_indicators(prices_df: pd.DataFrame) -> pd.DataFrame:
    """Attach indicator columns used by swing gates and lenses."""
    df = prices_df.copy().sort_values("date").reset_index(drop=True)
    df["SMA_200"] = _sma(df["close"], 200)
    df["RSI_14"] = _rsi(df["close"], 14)
    df["VOL_SMA_20"] = _sma(df["volume"].astype(float), _AVG_WINDOW)
    df["ATR_14"] = _atr(df["high"], df["low"], df["close"], 14)
    df["OBV"] = _obv(df["close"], df["volume"])

    macd_line_s, macd_signal_s, _macd_hist_s = _macd(df["close"], 12, 26, 9)
    df["MACD_12_26_9"] = macd_line_s
    df["MACDs_12_26_9"] = macd_signal_s

    df["traded_value"] = df["close"].astype(float) * df["volume"].astype(float)
    return df


def _avg_last_n(series: pd.Series, n: int = _AVG_WINDOW) -> float | None:
    tail = series.tail(n)
    if len(tail) < n:
        return None
    return _safe_float(tail.mean())


def check_swing_liquidity_gate(
    prices_df: pd.DataFrame,
    *,
    min_avg_traded_value: float,
    min_avg_volume: int,
    min_price: float,
    min_rows: int,
) -> SwingRejectionReason | None:
    """Return the first liquidity/hygiene rejection reason, or None if the symbol passes."""
    if len(prices_df) < min_rows:
        return SwingRejectionReason.INSUFFICIENT_DATA

    df = prices_df.copy().sort_values("date").reset_index(drop=True)
    last_close = _safe_float(df.iloc[-1].get("close"))
    if last_close is not None and last_close < min_price:
        return SwingRejectionReason.BELOW_PRICE_FLOOR

    avg_volume = _avg_last_n(df["volume"].astype(float))
    if avg_volume is not None and avg_volume < min_avg_volume:
        return SwingRejectionReason.ILLIQUID_VOLUME

    traded_value = df["close"].astype(float) * df["volume"].astype(float)
    avg_traded_value = _avg_last_n(traded_value)
    if avg_traded_value is not None and avg_traded_value < min_avg_traded_value:
        return SwingRejectionReason.ILLIQUID_VALUE

    return None


def check_volatility_band(
    prices_df: pd.DataFrame,
    *,
    atr_pct_min: float,
    atr_pct_max: float,
) -> bool:
    """Return True when ATR14 / latest close * 100 is within the inclusive band."""
    df = _prepare_indicators(prices_df)
    last = df.iloc[-1]
    close_val = _safe_float(last.get("close"))
    atr_val = _safe_float(last.get("ATR_14"))
    if close_val is None or atr_val is None or close_val <= 0:
        return False
    atr_pct = atr_val / close_val * 100.0
    return atr_pct_min <= atr_pct <= atr_pct_max


def score_momentum_breakout(
    prices_df: pd.DataFrame,
    *,
    lookback_days: int,
    volume_spike_mult: float,
) -> bool:
    """Momentum breakout lens: trend, range break, volume spike, MACD, rising OBV."""
    df = _prepare_indicators(prices_df)
    if len(df) < lookback_days + 1:
        return False

    last = df.iloc[-1]
    close_val = _safe_float(last.get("close"))
    sma_200 = _safe_float(last.get("SMA_200"))
    vol_sma_20 = _safe_float(last.get("VOL_SMA_20"))
    current_vol = _safe_float(last.get("volume"))
    macd_line = _safe_float(last.get("MACD_12_26_9"))
    macd_signal = _safe_float(last.get("MACDs_12_26_9"))
    obv_today = _safe_float(last.get("OBV"))
    obv_5d_ago = _safe_float(df.iloc[-6].get("OBV")) if len(df) >= 6 else None

    if close_val is None or sma_200 is None or close_val <= sma_200:
        return False

    prior_highs = df.iloc[-(lookback_days + 1):-1]["high"].astype(float)
    if prior_highs.empty:
        return False
    if close_val <= float(prior_highs.max()):
        return False

    if (
        current_vol is None
        or vol_sma_20 is None
        or vol_sma_20 <= 0
        or current_vol <= volume_spike_mult * vol_sma_20
    ):
        return False

    if macd_line is None or macd_signal is None or macd_line <= macd_signal:
        return False

    if obv_today is None or obv_5d_ago is None or obv_today <= obv_5d_ago:
        return False

    return True


def score_pullback_uptrend(prices_df: pd.DataFrame) -> bool:
    """Pullback-in-uptrend lens: above SMA200, RSI recovery from oversold, contracting volume."""
    df = _prepare_indicators(prices_df)
    if len(df) < 6:
        return False

    last = df.iloc[-1]
    close_val = _safe_float(last.get("close"))
    sma_200 = _safe_float(last.get("SMA_200"))
    rsi_today = _safe_float(last.get("RSI_14"))
    rsi_yesterday = _safe_float(df.iloc[-2].get("RSI_14"))
    vol_sma_today = _safe_float(last.get("VOL_SMA_20"))
    vol_sma_5d_ago = _safe_float(df.iloc[-6].get("VOL_SMA_20"))

    if close_val is None or sma_200 is None or close_val <= sma_200:
        return False

    recent_rsi = df.iloc[-5:]["RSI_14"].apply(_safe_float)
    had_oversold = any(r is not None and r < 40.0 for r in recent_rsi)
    if not had_oversold:
        return False

    if rsi_today is None or rsi_yesterday is None or rsi_today <= rsi_yesterday:
        return False

    if (
        vol_sma_today is None
        or vol_sma_5d_ago is None
        or vol_sma_today >= vol_sma_5d_ago
    ):
        return False

    return True


def score_relative_strength(
    prices_df: pd.DataFrame,
    benchmark_df: pd.DataFrame | None,
) -> bool | None:
    """Relative-strength lens: 20-day return beats benchmark. None when benchmark unavailable."""
    if benchmark_df is None or len(benchmark_df) < _AVG_WINDOW + 1:
        return None

    stock = prices_df.copy().sort_values("date").reset_index(drop=True)
    bench = benchmark_df.copy().sort_values("date").reset_index(drop=True)
    if len(stock) < _AVG_WINDOW + 1:
        return None

    stock_close_today = _safe_float(stock.iloc[-1].get("close"))
    stock_close_20d = _safe_float(stock.iloc[-(_AVG_WINDOW + 1)].get("close"))
    bench_close_today = _safe_float(bench.iloc[-1].get("close"))
    bench_close_20d = _safe_float(bench.iloc[-(_AVG_WINDOW + 1)].get("close"))

    if None in (stock_close_today, stock_close_20d, bench_close_today, bench_close_20d):
        return None
    if stock_close_20d <= 0 or bench_close_20d <= 0:
        return None

    stock_return = (stock_close_today / stock_close_20d) - 1.0
    bench_return = (bench_close_today / bench_close_20d) - 1.0
    return stock_return > bench_return


def compute_swing_signal(
    prices_df: pd.DataFrame,
    symbol: str,
    benchmark_df: pd.DataFrame | None,
    *,
    min_avg_traded_value: float,
    min_avg_volume: int,
    min_price: float,
    min_rows: int,
    atr_pct_min: float,
    atr_pct_max: float,
    lookback_days: int,
    volume_spike_mult: float,
) -> SwingSignal | None:
    """Run the three-stage swing screener pipeline for one symbol."""
    log = _log.bind(symbol=symbol)

    if len(prices_df) < min_rows:
        log.warning("swing_screener.insufficient_data", rows=len(prices_df), required=min_rows)
        return None

    df = prices_df.copy().sort_values("date").reset_index(drop=True)
    enriched = _prepare_indicators(df)

    last = enriched.iloc[-1]
    close_val = _safe_float(last.get("close"))
    atr_val = _safe_float(last.get("ATR_14"))
    atr_pct = (atr_val / close_val * 100.0) if close_val and atr_val and close_val > 0 else 0.0

    traded_value = enriched["close"].astype(float) * enriched["volume"].astype(float)
    avg_traded_value = _avg_last_n(traded_value) or 0.0
    avg_volume = _avg_last_n(enriched["volume"].astype(float)) or 0.0

    rejection = check_swing_liquidity_gate(
        df,
        min_avg_traded_value=min_avg_traded_value,
        min_avg_volume=min_avg_volume,
        min_price=min_price,
        min_rows=min_rows,
    )
    if rejection is not None:
        return SwingSignal(
            symbol=symbol,
            atr_pct=atr_pct,
            avg_traded_value=avg_traded_value,
            avg_volume=avg_volume,
            lenses=[],
            rejection_reason=rejection,
        )

    passes_volatility = check_volatility_band(
        df,
        atr_pct_min=atr_pct_min,
        atr_pct_max=atr_pct_max,
    )

    lenses: list[SwingLens] = []
    if passes_volatility:
        if score_momentum_breakout(
            df,
            lookback_days=lookback_days,
            volume_spike_mult=volume_spike_mult,
        ):
            lenses.append(SwingLens.MOMENTUM_BREAKOUT)
        if score_pullback_uptrend(df):
            lenses.append(SwingLens.PULLBACK_UPTREND)
        rel_strength = score_relative_strength(df, benchmark_df)
        if rel_strength is True:
            lenses.append(SwingLens.RELATIVE_STRENGTH)

    log.info(
        "swing_screener.computed",
        symbol=symbol,
        atr_pct=round(atr_pct, 2),
        passes_volatility=passes_volatility,
        lenses=[lens.value for lens in lenses],
    )

    return SwingSignal(
        symbol=symbol,
        atr_pct=atr_pct,
        avg_traded_value=avg_traded_value,
        avg_volume=avg_volume,
        lenses=lenses,
        rejection_reason=None,
    )
