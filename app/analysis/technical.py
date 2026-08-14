"""Technical analysis: four-layer indicator computation and regime classification.

Indicators (SMA, RSI, MACD, ATR) are computed with pure pandas/numpy to the
same formulas used by pandas-ta, avoiding the numba build-time dependency that
is incompatible with Python 3.14.  All indicator parameters and column-naming
conventions match pandas-ta's defaults so the implementation can be swapped in
later without changing callers.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

import numpy as np
import pandas as pd
import structlog

_log = structlog.get_logger(__name__)

_MIN_ROWS: int = 200
_VOLUME_GATE_FACTOR: float = 0.8
_VOL_SMA_PERIOD: int = 20

# Layer 4 scoring weights
_RSI_WEIGHT: float = 0.30
_REGIME_WEIGHT: float = 0.40
_MACD_WEIGHT: float = 0.30

# Regime scores
_REGIME_SCORE: dict[str, float] = {
    "BULLISH": 80.0,
    "NEUTRAL": 50.0,
    "BEARISH": 20.0,
}

# Technical modifier bounds
_MODIFIER_BULLISH: float = 5.0
_MODIFIER_BEARISH: float = -5.0
_MODIFIER_NEUTRAL: float = 0.0


@dataclass
class TechnicalSignal:
    """Result of the four-layer technical analysis pipeline."""

    symbol: str
    as_of_date: date
    trend_regime: Literal["BULLISH", "BEARISH", "NEUTRAL"]
    volume_confirmed: bool
    rsi: float | None
    macd_line: float | None
    macd_signal: float | None
    macd_hist: float | None
    sma_20: float | None
    sma_50: float | None
    sma_100: float | None
    sma_200: float | None
    atr: float | None
    technical_score: float  # 0–100
    technical_modifier: float  # -5 to +5, fed into composite engine


# ── Indicator implementations ──────────────────────────────────────────────────

def _sma(series: pd.Series, length: int) -> pd.Series:
    """Simple Moving Average."""
    return series.rolling(window=length, min_periods=length).mean()


def _ema(series: pd.Series, length: int) -> pd.Series:
    """Exponential Moving Average (Wilder-style span=length)."""
    return series.ewm(span=length, adjust=False, min_periods=length).mean()


def _ema_public(series: pd.Series, length: int) -> pd.Series:
    """Public EMA entry point for callers outside this module."""
    return _ema(series, length)


def _obv(close: pd.Series, volume: pd.Series) -> pd.Series:
    """On-Balance Volume: cumulative sum of volume signed by close direction."""
    direction = np.sign(close.diff())
    direction.iloc[0] = 0.0
    signed_volume = volume.astype(float) * direction
    return signed_volume.cumsum()


def _rsi(close: pd.Series, length: int = 14) -> pd.Series:
    """RSI using Wilder's smoothing (matches pandas-ta default)."""
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1 / length, adjust=False, min_periods=length).mean()
    avg_loss = loss.ewm(alpha=1 / length, adjust=False, min_periods=length).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return 100.0 - (100.0 / (1.0 + rs))


def _macd(
    close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """MACD line, signal line, and histogram (matches pandas-ta MACD_f_s_sg naming)."""
    ema_fast = _ema(close, fast)
    ema_slow = _ema(close, slow)
    macd_line = ema_fast - ema_slow
    signal_line = _ema(macd_line, signal)
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def _atr(high: pd.Series, low: pd.Series, close: pd.Series, length: int = 14) -> pd.Series:
    """Average True Range (Wilder smoothing, matches pandas-ta default)."""
    prev_close = close.shift(1)
    tr = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / length, adjust=False, min_periods=length).mean()


# ── Scoring helpers ────────────────────────────────────────────────────────────

def _safe_float(value: object) -> float | None:
    """Convert a value to float, returning None for NaN or unconvertible types."""
    if value is None:
        return None
    try:
        f = float(value)  # type: ignore[arg-type]
        return None if np.isnan(f) else f
    except (TypeError, ValueError):
        return None


def _score_rsi(rsi: float | None) -> float:
    """Map RSI to a 0–100 contribution score.

    RSI < 40   → 0 to 30 (linear)
    RSI 40–60  → 50 (neutral zone)
    RSI > 60   → 50 to 80 (linear, capped at 80)
    """
    if rsi is None:
        return 50.0
    if rsi < 40.0:
        return rsi * 0.75  # 0 at RSI=0, 30 at RSI=40
    if rsi <= 60.0:
        return 50.0
    return min(80.0, 50.0 + (rsi - 60.0) * 0.75)  # 80 at RSI=100


def _score_macd(macd_hist: float | None, prev_macd_hist: float | None) -> float:
    """Map MACD histogram direction to a 0–100 contribution score.

    Positive + rising  → 80
    Positive (flat)    → 65
    Zero / unknown     → 50
    Negative (flat)    → 35
    Negative + falling → 20
    """
    if macd_hist is None:
        return 50.0
    if macd_hist > 0:
        if prev_macd_hist is not None and macd_hist > prev_macd_hist:
            return 80.0
        return 65.0
    if macd_hist < 0:
        if prev_macd_hist is not None and macd_hist < prev_macd_hist:
            return 20.0
        return 35.0
    return 50.0


# ── Main entry point ───────────────────────────────────────────────────────────

def compute_technical(prices_df: pd.DataFrame, symbol: str) -> TechnicalSignal | None:
    """Compute technical indicators and produce a TechnicalSignal.

    Applies a four-layer pipeline:
      Layer 1 — indicator computation (SMA, RSI, MACD, ATR, volume SMA)
      Layer 2 — trend regime classification (BULLISH / BEARISH / NEUTRAL)
      Layer 3 — volume confirmation gate (volume > 20-day avg × 0.8)
      Layer 4 — weighted technical sub-score (RSI 30%, regime 40%, MACD 30%)

    Args:
        prices_df: DataFrame with columns date, open, high, low, close, volume
                   sorted ascending by date. Must contain at least 200 rows.
        symbol:    PSX ticker symbol (e.g. "ENGRO").

    Returns:
        TechnicalSignal on success, None if fewer than 200 rows are present.
    """
    log = _log.bind(symbol=symbol)

    if len(prices_df) < _MIN_ROWS:
        log.warning(
            "technical.insufficient_data",
            rows=len(prices_df),
            required=_MIN_ROWS,
        )
        return None

    df = prices_df.copy().sort_values("date").reset_index(drop=True)

    # ── Layer 1: compute all indicators ────────────────────────────────────────
    df["SMA_20"] = _sma(df["close"], 20)
    df["SMA_50"] = _sma(df["close"], 50)
    df["SMA_100"] = _sma(df["close"], 100)
    df["SMA_200"] = _sma(df["close"], 200)
    df["RSI_14"] = _rsi(df["close"], 14)
    df["VOL_SMA_20"] = _sma(df["volume"].astype(float), _VOL_SMA_PERIOD)
    df["ATR_14"] = _atr(df["high"], df["low"], df["close"], 14)

    macd_line_s, macd_signal_s, macd_hist_s = _macd(df["close"], 12, 26, 9)
    df["MACD_12_26_9"] = macd_line_s
    df["MACDs_12_26_9"] = macd_signal_s
    df["MACDh_12_26_9"] = macd_hist_s

    # ── Extract last-row values ────────────────────────────────────────────────
    last: pd.Series = df.iloc[-1]
    prev: pd.Series | None = df.iloc[-2] if len(df) >= 2 else None

    close_val = _safe_float(last.get("close"))
    sma_20 = _safe_float(last.get("SMA_20"))
    sma_50 = _safe_float(last.get("SMA_50"))
    sma_100 = _safe_float(last.get("SMA_100"))
    sma_200 = _safe_float(last.get("SMA_200"))
    rsi = _safe_float(last.get("RSI_14"))
    vol_sma_20 = _safe_float(last.get("VOL_SMA_20"))
    atr = _safe_float(last.get("ATR_14"))
    macd_line = _safe_float(last.get("MACD_12_26_9"))
    macd_signal_val = _safe_float(last.get("MACDs_12_26_9"))
    macd_hist_val = _safe_float(last.get("MACDh_12_26_9"))
    prev_macd_hist = _safe_float(prev.get("MACDh_12_26_9")) if prev is not None else None

    raw_date = last.get("date")
    if isinstance(raw_date, date):
        as_of_date = raw_date
    else:
        as_of_date = pd.Timestamp(raw_date).date()

    # ── Layer 2: trend regime classification ──────────────────────────────────
    if close_val is not None and sma_50 is not None and sma_200 is not None:
        if close_val > sma_50 > sma_200:
            trend_regime: Literal["BULLISH", "BEARISH", "NEUTRAL"] = "BULLISH"
        elif close_val < sma_50 < sma_200:
            trend_regime = "BEARISH"
        else:
            trend_regime = "NEUTRAL"
    else:
        trend_regime = "NEUTRAL"

    # ── Layer 3: volume gate ───────────────────────────────────────────────────
    current_vol = _safe_float(last.get("volume"))
    if current_vol is not None and vol_sma_20 is not None and vol_sma_20 > 0:
        volume_confirmed = current_vol > vol_sma_20 * _VOLUME_GATE_FACTOR
    else:
        volume_confirmed = False

    # ── Layer 4: technical sub-score (0–100) ──────────────────────────────────
    rsi_score = _score_rsi(rsi)
    macd_score = _score_macd(macd_hist_val, prev_macd_hist)
    regime_score = _REGIME_SCORE[trend_regime]

    technical_score = (
        rsi_score * _RSI_WEIGHT
        + regime_score * _REGIME_WEIGHT
        + macd_score * _MACD_WEIGHT
    )
    technical_score = max(0.0, min(100.0, technical_score))

    # Technical modifier for the composite engine
    if trend_regime == "BULLISH" and volume_confirmed:
        technical_modifier = _MODIFIER_BULLISH
    elif trend_regime == "BEARISH" and volume_confirmed:
        technical_modifier = _MODIFIER_BEARISH
    else:
        technical_modifier = _MODIFIER_NEUTRAL

    log.info(
        "technical.computed",
        symbol=symbol,
        as_of_date=str(as_of_date),
        regime=trend_regime,
        volume_confirmed=volume_confirmed,
        rsi=rsi,
        technical_score=round(technical_score, 2),
        technical_modifier=technical_modifier,
    )

    return TechnicalSignal(
        symbol=symbol,
        as_of_date=as_of_date,
        trend_regime=trend_regime,
        volume_confirmed=volume_confirmed,
        rsi=rsi,
        macd_line=macd_line,
        macd_signal=macd_signal_val,
        macd_hist=macd_hist_val,
        sma_20=sma_20,
        sma_50=sma_50,
        sma_100=sma_100,
        sma_200=sma_200,
        atr=atr,
        technical_score=technical_score,
        technical_modifier=technical_modifier,
    )
