"""Unit tests for app/analysis/swing_screener.py."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest

from app.analysis.swing_screener import (
    SwingLens,
    SwingRejectionReason,
    check_swing_liquidity_gate,
    check_volatility_band,
    compute_swing_signal,
    score_momentum_breakout,
    score_pullback_uptrend,
    score_relative_strength,
)
from app.analysis.technical import _ema_public, _obv

_BASE_DATE = date(2024, 1, 2)
_GATE_DEFAULTS = dict(
    min_avg_traded_value=20_000_000.0,
    min_avg_volume=100_000,
    min_price=5.0,
    min_rows=200,
)
_COMPUTE_DEFAULTS = dict(
    **_GATE_DEFAULTS,
    atr_pct_min=2.0,
    atr_pct_max=6.0,
    lookback_days=20,
    volume_spike_mult=1.5,
)
_COMPUTE_RELAXED = dict(
    min_avg_traded_value=1.0,
    min_avg_volume=1,
    min_price=1.0,
    min_rows=200,
    atr_pct_min=0.0,
    atr_pct_max=100.0,
    lookback_days=20,
    volume_spike_mult=1.5,
)


def _make_prices(
    n: int,
    *,
    start_close: float = 100.0,
    trend: float = 0.1,
    volume: int = 1_000_000,
    daily_range: float = 2.0,
) -> pd.DataFrame:
    dates = [_BASE_DATE + timedelta(days=i) for i in range(n)]
    closes = [start_close + i * trend for i in range(n)]
    return pd.DataFrame(
        {
            "date": dates,
            "open": [c - 0.5 for c in closes],
            "high": [c + daily_range for c in closes],
            "low": [c - daily_range for c in closes],
            "close": closes,
            "volume": [volume] * n,
        }
    )


def _make_liquid_prices(n: int = 250) -> pd.DataFrame:
    """Healthy liquid series that passes the default liquidity gate."""
    return _make_prices(
        n,
        start_close=80.0,
        trend=0.4,
        volume=2_000_000,
        daily_range=2.5,
    )


def _make_shell_prices(n: int = 250) -> pd.DataFrame:
    """META-like shell: low price and near-zero volume."""
    df = _make_prices(n, start_close=2.0, trend=0.0, volume=50, daily_range=0.05)
    df.loc[df.index[-20:], "volume"] = 10
    return df


# ── Indicator additions ────────────────────────────────────────────────────────


class TestIndicatorAdditions:
    def test_ema_public_matches_internal_ema(self) -> None:
        series = pd.Series([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0])
        ema = _ema_public(series, 5)
        assert ema.iloc[-1] == pytest.approx(series.ewm(span=5, adjust=False, min_periods=5).mean().iloc[-1])

    def test_obv_rises_on_up_days(self) -> None:
        close = pd.Series([10.0, 11.0, 12.0, 11.5, 12.5])
        volume = pd.Series([100.0, 200.0, 150.0, 120.0, 180.0])
        obv = _obv(close, volume)
        assert obv.iloc[-1] > obv.iloc[0]


# ── Stage 1: liquidity gate ────────────────────────────────────────────────────


class TestSwingLiquidityGate:
    def test_insufficient_data(self) -> None:
        df = _make_liquid_prices(199)
        reason = check_swing_liquidity_gate(df, **_GATE_DEFAULTS)
        assert reason == SwingRejectionReason.INSUFFICIENT_DATA

    def test_below_price_floor(self) -> None:
        df = _make_liquid_prices()
        df.loc[df.index[-1], "close"] = 4.5
        reason = check_swing_liquidity_gate(df, **_GATE_DEFAULTS)
        assert reason == SwingRejectionReason.BELOW_PRICE_FLOOR

    def test_illiquid_volume(self) -> None:
        df = _make_liquid_prices()
        df.loc[df.index[-20:], "volume"] = 1_000
        reason = check_swing_liquidity_gate(df, **_GATE_DEFAULTS)
        assert reason == SwingRejectionReason.ILLIQUID_VOLUME

    def test_illiquid_value(self) -> None:
        df = _make_liquid_prices()
        df.loc[df.index[-20:], "volume"] = 150_000
        df.loc[df.index[-20:], "close"] = 10.0
        reason = check_swing_liquidity_gate(df, **_GATE_DEFAULTS)
        assert reason == SwingRejectionReason.ILLIQUID_VALUE

    def test_passes_healthy_series(self) -> None:
        df = _make_liquid_prices()
        reason = check_swing_liquidity_gate(df, **_GATE_DEFAULTS)
        assert reason is None


# ── Stage 2: volatility band ───────────────────────────────────────────────────


class TestVolatilityBand:
    def test_below_band(self) -> None:
        df = _make_liquid_prices()
        df["high"] = df["close"] + 0.05
        df["low"] = df["close"] - 0.05
        assert check_volatility_band(df, atr_pct_min=2.0, atr_pct_max=6.0) is False

    def test_within_band(self) -> None:
        df = _make_liquid_prices()
        assert check_volatility_band(df, atr_pct_min=2.0, atr_pct_max=6.0) is True

    def test_above_band(self) -> None:
        df = _make_liquid_prices()
        df["high"] = df["close"] + 20.0
        df["low"] = df["close"] - 20.0
        assert check_volatility_band(df, atr_pct_min=2.0, atr_pct_max=6.0) is False


# ── Stage 3: setup lenses ──────────────────────────────────────────────────────


class TestMomentumBreakoutLens:
    def test_fires_on_breakout_conditions(self) -> None:
        df = _make_liquid_prices()
        consolidation_high = float(df.iloc[-21:-1]["high"].max())
        df.loc[df.index[-1], "close"] = consolidation_high + 5.0
        df.loc[df.index[-1], "high"] = consolidation_high + 6.0
        df.loc[df.index[-1], "volume"] = 10_000_000
        assert score_momentum_breakout(df, lookback_days=20, volume_spike_mult=1.5) is True

    def test_does_not_fire_without_breakout(self) -> None:
        df = _make_liquid_prices()
        consolidation_high = float(df.iloc[-21:-1]["high"].max())
        df.loc[df.index[-1], "close"] = consolidation_high - 1.0
        assert score_momentum_breakout(df, lookback_days=20, volume_spike_mult=1.5) is False


class TestPullbackUptrendLens:
    def test_fires_on_rsi_recovery_with_contracting_volume(self) -> None:
        df = _make_liquid_prices()
        df.loc[df.index[-5], "close"] = df.loc[df.index[-6], "close"] * 0.85
        df.loc[df.index[-4], "close"] = df.loc[df.index[-5], "close"] * 0.98
        df.loc[df.index[-3], "close"] = df.loc[df.index[-4], "close"] * 1.01
        df.loc[df.index[-2], "close"] = df.loc[df.index[-3], "close"] * 1.01
        df.loc[df.index[-1], "close"] = df.loc[df.index[-2], "close"] * 1.02
        df.loc[df.index[-21:-6], "volume"] = 5_000_000
        df.loc[df.index[-5:], "volume"] = 500_000
        assert score_pullback_uptrend(df) is True

    def test_does_not_fire_without_oversold_rsi(self) -> None:
        df = _make_liquid_prices()
        assert score_pullback_uptrend(df) is False


class TestRelativeStrengthLens:
    def test_returns_none_without_benchmark(self) -> None:
        df = _make_liquid_prices()
        assert score_relative_strength(df, None) is None

    def test_beats_benchmark_when_stock_outperforms(self) -> None:
        stock = _make_liquid_prices()
        benchmark = _make_prices(250, start_close=100.0, trend=0.05, volume=1_000_000)
        assert score_relative_strength(stock, benchmark) is True

    def test_lags_benchmark_when_stock_underperforms(self) -> None:
        stock = _make_prices(250, start_close=100.0, trend=0.01, volume=2_000_000)
        benchmark = _make_liquid_prices()
        assert score_relative_strength(stock, benchmark) is False

    def test_relative_strength_lens_fires_when_stock_outperforms(self) -> None:
        stock = _make_liquid_prices()
        benchmark = _make_prices(250, start_close=100.0, trend=0.05, volume=1_000_000)
        signal = compute_swing_signal(stock, "OUTPERFORM", benchmark, **_COMPUTE_RELAXED)
        assert signal is not None
        assert signal.rejection_reason is None
        assert SwingLens.RELATIVE_STRENGTH in signal.lenses

    def test_relative_strength_lens_absent_when_stock_underperforms(self) -> None:
        stock = _make_prices(250, start_close=100.0, trend=0.01, volume=2_000_000)
        benchmark = _make_liquid_prices()
        signal = compute_swing_signal(stock, "LAGGER", benchmark, **_COMPUTE_RELAXED)
        assert signal is not None
        assert signal.rejection_reason is None
        assert SwingLens.RELATIVE_STRENGTH not in signal.lenses


# ── Regression: shell company must never score ────────────────────────────────


class TestSwingScreenerRegression:
    def test_shell_company_rejected_at_stage_one(self) -> None:
        df = _make_shell_prices()
        signal = compute_swing_signal(df, "META", None, **_COMPUTE_DEFAULTS)
        assert signal is not None
        assert signal.rejection_reason is not None
        assert signal.lenses == []

    def test_shell_company_absent_from_passing_candidates(self) -> None:
        healthy = compute_swing_signal(_make_liquid_prices(), "HEALTHY", None, **_COMPUTE_DEFAULTS)
        shell = compute_swing_signal(_make_shell_prices(), "META", None, **_COMPUTE_DEFAULTS)
        passing = [
            s
            for s in (healthy, shell)
            if s is not None and s.rejection_reason is None
        ]
        symbols = {s.symbol for s in passing}
        assert "META" not in symbols
