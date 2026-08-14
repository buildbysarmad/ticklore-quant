"""Unit tests for app/analysis/technical.py — all acceptance criteria."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from app.analysis.technical import TechnicalSignal, _score_macd, _score_rsi, compute_technical

# ── Fixture helpers ────────────────────────────────────────────────────────────

_BASE_DATE = date(2024, 1, 2)


def _make_prices(
    n: int,
    *,
    start_close: float = 100.0,
    trend: float = 0.1,
    volume: int = 1_000_000,
) -> pd.DataFrame:
    """Generate a synthetic price DataFrame with a steady uptrend."""
    dates = [_BASE_DATE + timedelta(days=i) for i in range(n)]
    closes = [start_close + i * trend for i in range(n)]
    return pd.DataFrame(
        {
            "date": dates,
            "open": [c - 0.5 for c in closes],
            "high": [c + 1.0 for c in closes],
            "low": [c - 1.0 for c in closes],
            "close": closes,
            "volume": [volume] * n,
        }
    )


def _make_bullish_prices(n: int = 250) -> pd.DataFrame:
    """250 rows with strong uptrend so that close > SMA50 > SMA200."""
    return _make_prices(n, start_close=50.0, trend=0.5)


def _make_low_volume_prices(n: int = 250) -> pd.DataFrame:
    """250 rows where final volume is far below 20-day average."""
    df = _make_prices(n, start_close=50.0, trend=0.5, volume=1_000_000)
    # Spike historical volume so 20-day avg is high, then crash the last row
    df.loc[df.index[-21:-1], "volume"] = 10_000_000
    df.loc[df.index[-1], "volume"] = 1  # near-zero → below gate
    return df


# ── AC 1: 250-row fixture returns TechnicalSignal ─────────────────────────────

def test_compute_technical_returns_signal_with_sufficient_data() -> None:
    df = _make_bullish_prices(250)
    signal = compute_technical(df, "TEST")
    assert signal is not None
    assert isinstance(signal, TechnicalSignal)
    assert signal.symbol == "TEST"


# ── AC 2: <200 rows returns None ──────────────────────────────────────────────

def test_compute_technical_returns_none_with_insufficient_data() -> None:
    df = _make_prices(150)
    result = compute_technical(df, "TEST")
    assert result is None


def test_compute_technical_returns_none_with_exactly_199_rows() -> None:
    df = _make_prices(199)
    result = compute_technical(df, "TEST")
    assert result is None


def test_compute_technical_returns_signal_with_exactly_200_rows() -> None:
    df = _make_bullish_prices(200)
    result = compute_technical(df, "TEST")
    assert result is not None


# ── AC 3: BULLISH regime correctly classified ─────────────────────────────────

def test_bullish_regime_from_uptrend_fixture() -> None:
    df = _make_bullish_prices(250)
    signal = compute_technical(df, "TEST")
    assert signal is not None
    assert signal.trend_regime == "BULLISH"


def test_bearish_regime_from_downtrend_fixture() -> None:
    df = _make_prices(250, start_close=200.0, trend=-0.5)
    signal = compute_technical(df, "TEST")
    assert signal is not None
    assert signal.trend_regime == "BEARISH"


# ── AC 4: Low-volume fixture → volume_confirmed = False ──────────────────────

def test_volume_confirmed_false_when_volume_is_low() -> None:
    df = _make_low_volume_prices(250)
    signal = compute_technical(df, "TEST")
    assert signal is not None
    assert signal.volume_confirmed is False


def test_volume_confirmed_true_when_volume_is_normal() -> None:
    df = _make_bullish_prices(250)
    signal = compute_technical(df, "TEST")
    assert signal is not None
    assert signal.volume_confirmed is True


# ── AC 5: technical_score is in range 0–100 ───────────────────────────────────

def test_technical_score_in_range_bullish() -> None:
    df = _make_bullish_prices(250)
    signal = compute_technical(df, "TEST")
    assert signal is not None
    assert 0.0 <= signal.technical_score <= 100.0


def test_technical_score_in_range_bearish() -> None:
    df = _make_prices(250, start_close=200.0, trend=-0.5)
    signal = compute_technical(df, "TEST")
    assert signal is not None
    assert 0.0 <= signal.technical_score <= 100.0


# ── AC 6: technical_modifier is in range -5 to +5 ────────────────────────────

def test_technical_modifier_in_range_bullish_confirmed() -> None:
    df = _make_bullish_prices(250)
    signal = compute_technical(df, "TEST")
    assert signal is not None
    assert -5.0 <= signal.technical_modifier <= 5.0


def test_technical_modifier_plus5_bullish_volume_confirmed() -> None:
    df = _make_bullish_prices(250)
    signal = compute_technical(df, "TEST")
    assert signal is not None
    if signal.trend_regime == "BULLISH" and signal.volume_confirmed:
        assert signal.technical_modifier == 5.0


def test_technical_modifier_minus5_bearish_volume_confirmed() -> None:
    df = _make_prices(250, start_close=200.0, trend=-0.5)
    signal = compute_technical(df, "TEST")
    assert signal is not None
    if signal.trend_regime == "BEARISH" and signal.volume_confirmed:
        assert signal.technical_modifier == -5.0


def test_technical_modifier_zero_when_low_volume() -> None:
    df = _make_low_volume_prices(250)
    signal = compute_technical(df, "TEST")
    assert signal is not None
    assert signal.technical_modifier == 0.0


# ── AC 7: All unit tests use fixture DataFrames (no DB) ───────────────────────
# (Verified by the absence of any DB/async fixtures above)

# ── Helper function tests ─────────────────────────────────────────────────────

def test_score_rsi_neutral_zone() -> None:
    assert _score_rsi(50.0) == 50.0
    assert _score_rsi(40.0) == 50.0
    assert _score_rsi(60.0) == 50.0


def test_score_rsi_below_40() -> None:
    score = _score_rsi(20.0)
    assert score < 30.0
    assert score >= 0.0


def test_score_rsi_above_60() -> None:
    score = _score_rsi(80.0)
    assert 50.0 < score <= 80.0


def test_score_rsi_none_returns_50() -> None:
    assert _score_rsi(None) == 50.0


def test_score_macd_positive_rising() -> None:
    assert _score_macd(0.5, 0.3) == 80.0


def test_score_macd_negative_falling() -> None:
    assert _score_macd(-0.5, -0.3) == 20.0


def test_score_macd_none_returns_50() -> None:
    assert _score_macd(None, None) == 50.0


def test_signal_date_matches_last_row() -> None:
    df = _make_bullish_prices(250)
    signal = compute_technical(df, "TEST")
    assert signal is not None
    assert signal.as_of_date == df["date"].iloc[-1]


def test_sma_values_populated() -> None:
    df = _make_bullish_prices(250)
    signal = compute_technical(df, "TEST")
    assert signal is not None
    assert signal.sma_20 is not None
    assert signal.sma_50 is not None
    assert signal.sma_100 is not None
    assert signal.sma_200 is not None


def test_atr_populated() -> None:
    df = _make_bullish_prices(250)
    signal = compute_technical(df, "TEST")
    assert signal is not None
    assert signal.atr is not None
    assert signal.atr > 0.0
