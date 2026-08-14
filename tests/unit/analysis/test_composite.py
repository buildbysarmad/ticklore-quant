"""Unit tests for app/analysis/composite.py.

Covers:
  - compute_macro_adjustment: None input, individual component formulae,
    clamping at ±10
  - _determine_signal_and_strength: all six threshold buckets, both
    boundary values (69/70 and 44/45)
  - aggregate_composite: non-bank path, bank path, tech modifier application,
    composite score clamping
  - rank_universe: ordering, universe_rank assignment, sector_rank grouping
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.analysis.composite import (
    CompositeResult,
    _determine_signal_and_strength,
    aggregate_composite,
    compute_confidence_tier,
    compute_coverage_fraction,
    compute_macro_adjustment,
    rank_universe,
)
from app.analysis.fundamental_bank import BankFundamentalScore
from app.analysis.fundamental_nonbank import FundamentalScore
from app.analysis.technical import TechnicalSignal


# ── Fixtures ───────────────────────────────────────────────────────────────────

def _make_macro(
    sbp_policy_rate: float | None = 12.0,
    cpi_yoy: float | None = 10.0,
    pkr_usd: float | None = 280.0,
) -> Any:
    """Return a duck-typed macro snapshot."""
    ns = SimpleNamespace(
        sbp_policy_rate=Decimal(str(sbp_policy_rate)) if sbp_policy_rate is not None else None,
        cpi_yoy=Decimal(str(cpi_yoy)) if cpi_yoy is not None else None,
        cpi_mom=None,
        pkr_usd=Decimal(str(pkr_usd)) if pkr_usd is not None else None,
        snapshot_date=date(2025, 6, 1),
    )
    # Ensure it behaves like MacroSnapshot for isinstance checks
    return ns


def _make_nonbank_score(
    company_id: int = 1,
    symbol: str = "TEST",
    fiscal_year: int = 2024,
    fundamental_score: float = 60.0,
    quality_score: float = 60.0,
    valuation_score: float = 60.0,
    growth_score: float = 60.0,
    health_score: float = 60.0,
    data_quality_score: float = 85.0,  # healthy default — above SCORE_DATA_QUALITY_MIN
) -> FundamentalScore:
    return FundamentalScore(
        company_id=company_id,
        symbol=symbol,
        fiscal_year=fiscal_year,
        quality_score=quality_score,
        valuation_score=valuation_score,
        growth_score=growth_score,
        health_score=health_score,
        fundamental_score=fundamental_score,
        data_quality_score=data_quality_score,
        universe_size=10,
        sector_rank=None,
        universe_rank=1,
    )


def _make_bank_score(
    company_id: int = 2,
    symbol: str = "BANKTEST",
    fiscal_year: int = 2024,
    fundamental_score: float = 60.0,
) -> BankFundamentalScore:
    return BankFundamentalScore(
        company_id=company_id,
        symbol=symbol,
        fiscal_year=fiscal_year,
        profitability_score=60.0,
        valuation_score=60.0,
        asset_quality_score=60.0,
        capital_score=60.0,
        fundamental_score=fundamental_score,
        universe_size=5,
        sector_rank=None,
        universe_rank=1,
        data_quality_score=85.0,
    )


def _make_tech_signal(
    symbol: str = "TEST",
    trend_regime: str = "NEUTRAL",
    volume_confirmed: bool = False,
    technical_score: float = 50.0,
    technical_modifier: float = 0.0,
) -> TechnicalSignal:
    return TechnicalSignal(
        symbol=symbol,
        as_of_date=date(2025, 6, 1),
        trend_regime=trend_regime,  # type: ignore[arg-type]
        volume_confirmed=volume_confirmed,
        rsi=50.0,
        macd_line=0.0,
        macd_signal=0.0,
        macd_hist=0.0,
        sma_20=100.0,
        sma_50=100.0,
        sma_100=100.0,
        sma_200=100.0,
        atr=1.0,
        technical_score=technical_score,
        technical_modifier=technical_modifier,
    )


# ── compute_macro_adjustment ───────────────────────────────────────────────────

class TestComputeMacroAdjustment:
    def test_none_returns_zero(self) -> None:
        assert compute_macro_adjustment(None) == 0.0

    def test_all_none_fields_returns_zero(self) -> None:
        macro = _make_macro(sbp_policy_rate=None, cpi_yoy=None, pkr_usd=None)
        assert compute_macro_adjustment(macro) == 0.0

    def test_neutral_rate_no_policy_adjustment(self) -> None:
        # At 10% policy rate, policy_adj = -((10 - 10) / 10) * 5 = 0
        macro = _make_macro(sbp_policy_rate=10.0, cpi_yoy=None, pkr_usd=None)
        assert compute_macro_adjustment(macro) == pytest.approx(0.0, abs=1e-6)

    def test_high_policy_rate_negative_adjustment(self) -> None:
        # At 20% rate: -((20-10)/10)*5 = -5.0
        macro = _make_macro(sbp_policy_rate=20.0, cpi_yoy=None, pkr_usd=None)
        result = compute_macro_adjustment(macro)
        assert result == pytest.approx(-5.0, abs=1e-6)

    def test_low_policy_rate_positive_adjustment(self) -> None:
        # At 5% rate: -((5-10)/10)*5 = +2.5
        macro = _make_macro(sbp_policy_rate=5.0, cpi_yoy=None, pkr_usd=None)
        result = compute_macro_adjustment(macro)
        assert result == pytest.approx(2.5, abs=1e-6)

    def test_cpi_adjustment_at_20_percent(self) -> None:
        # cpi_adj = -(20/20)*3 = -3.0
        macro = _make_macro(sbp_policy_rate=10.0, cpi_yoy=20.0, pkr_usd=None)
        result = compute_macro_adjustment(macro)
        assert result == pytest.approx(-3.0, abs=1e-6)

    def test_pkr_at_reference_no_adjustment(self) -> None:
        # At 200 PKR/USD (reference), pkr_adj = 0
        macro = _make_macro(sbp_policy_rate=10.0, cpi_yoy=None, pkr_usd=200.0)
        result = compute_macro_adjustment(macro)
        assert result == pytest.approx(0.0, abs=1e-6)

    def test_pkr_weakness_negative_adjustment(self) -> None:
        # At 300 PKR/USD: -((300-200)/100)*2 = -2.0
        macro = _make_macro(sbp_policy_rate=10.0, cpi_yoy=None, pkr_usd=300.0)
        result = compute_macro_adjustment(macro)
        assert result == pytest.approx(-2.0, abs=1e-6)

    def test_clamped_at_minus_10(self) -> None:
        # Extreme rate (30%), extreme CPI (40%), extreme PKR (600)
        # policy: -((30-10)/10)*5 = -10
        # cpi: -(40/20)*3 = -6
        # pkr: -((600-200)/100)*2 = -8
        # sum = -24, clamped to -10
        macro = _make_macro(sbp_policy_rate=30.0, cpi_yoy=40.0, pkr_usd=600.0)
        result = compute_macro_adjustment(macro)
        assert result == -10.0

    def test_clamped_at_plus_10(self) -> None:
        # Low rate (0%), low CPI (0%), strong PKR (50)
        # policy: -((0-10)/10)*5 = +5
        # cpi: 0
        # pkr: -((50-200)/100)*2 = +3
        # sum = +8 (not clamped, but still below +10)
        macro = _make_macro(sbp_policy_rate=0.0, cpi_yoy=0.0, pkr_usd=50.0)
        result = compute_macro_adjustment(macro)
        assert result == pytest.approx(8.0, abs=1e-6)

    def test_clamped_at_plus_10_extreme(self) -> None:
        # Force a scenario that exceeds +10 to verify clamping
        macro = _make_macro(sbp_policy_rate=-40.0, cpi_yoy=0.0, pkr_usd=50.0)
        result = compute_macro_adjustment(macro)
        assert result == 10.0


# ── _determine_signal_and_strength ────────────────────────────────────────────

class TestDetermineSignalAndStrength:
    @pytest.mark.parametrize("score,expected_signal,expected_strength", [
        # BUY boundaries
        (80.0,  "BUY",  "STRONG"),
        (100.0, "BUY",  "STRONG"),
        (79.99, "BUY",  "MODERATE"),
        (70.0,  "BUY",  "MODERATE"),
        # HOLD boundaries
        (69.99, "HOLD", "WEAK"),
        (60.0,  "HOLD", "WEAK"),
        (59.99, "HOLD", "MODERATE"),
        (45.0,  "HOLD", "MODERATE"),
        # SELL boundaries  — key acceptance criteria: 69/70 and 44/45
        (44.99, "SELL", "WEAK"),
        (35.0,  "SELL", "WEAK"),
        (34.99, "SELL", "STRONG"),
        (0.0,   "SELL", "STRONG"),
    ])
    def test_threshold_boundaries(
        self, score: float, expected_signal: str, expected_strength: str
    ) -> None:
        signal, strength = _determine_signal_and_strength(score)
        assert signal == expected_signal
        assert strength == expected_strength

    def test_buy_at_exactly_70(self) -> None:
        signal, _ = _determine_signal_and_strength(70.0)
        assert signal == "BUY"

    def test_hold_at_exactly_69(self) -> None:
        signal, _ = _determine_signal_and_strength(69.0)
        assert signal == "HOLD"

    def test_sell_at_exactly_44(self) -> None:
        signal, _ = _determine_signal_and_strength(44.0)
        assert signal == "SELL"

    def test_hold_at_exactly_45(self) -> None:
        signal, _ = _determine_signal_and_strength(45.0)
        assert signal == "HOLD"


# ── aggregate_composite ────────────────────────────────────────────────────────

class TestAggregateComposite:
    def test_nonbank_basic(self) -> None:
        fund = _make_nonbank_score(fundamental_score=60.0)
        result = aggregate_composite(fund, None, None, is_bank=False)
        assert isinstance(result, CompositeResult)
        assert result.company_id == 1
        assert result.symbol == "TEST"
        assert result.composite_score == pytest.approx(60.0, abs=1e-3)
        assert result.signal == "HOLD"

    def test_nonbank_fields_populated(self) -> None:
        fund = _make_nonbank_score(
            quality_score=70.0, valuation_score=65.0, growth_score=55.0, health_score=50.0
        )
        result = aggregate_composite(fund, None, None, is_bank=False)
        assert result.quality_score == pytest.approx(70.0)
        assert result.valuation_score == pytest.approx(65.0)
        assert result.growth_score == pytest.approx(55.0)
        assert result.health_score == pytest.approx(50.0)
        assert result.profitability_score is None
        assert result.asset_quality_score is None
        assert result.capital_score is None

    def test_bank_basic(self) -> None:
        fund = _make_bank_score(fundamental_score=72.0)
        result = aggregate_composite(fund, None, None, is_bank=True)
        assert result.composite_score == pytest.approx(72.0, abs=1e-3)
        assert result.signal == "BUY"

    def test_bank_fields_populated(self) -> None:
        fund = _make_bank_score()
        result = aggregate_composite(fund, None, None, is_bank=True)
        assert result.profitability_score == pytest.approx(60.0)
        assert result.asset_quality_score == pytest.approx(60.0)
        assert result.capital_score == pytest.approx(60.0)
        assert result.quality_score is None
        assert result.growth_score is None
        assert result.health_score is None

    def test_bullish_tech_modifier_adds_five(self) -> None:
        fund = _make_nonbank_score(fundamental_score=65.0)
        tech = _make_tech_signal(trend_regime="BULLISH", volume_confirmed=True, technical_modifier=5.0)
        result = aggregate_composite(fund, tech, None, is_bank=False)
        assert result.composite_score == pytest.approx(70.0, abs=1e-3)
        assert result.signal == "BUY"

    def test_bearish_tech_modifier_subtracts_five(self) -> None:
        fund = _make_nonbank_score(fundamental_score=50.0)
        tech = _make_tech_signal(trend_regime="BEARISH", volume_confirmed=True, technical_modifier=-5.0)
        result = aggregate_composite(fund, tech, None, is_bank=False)
        assert result.composite_score == pytest.approx(45.0, abs=1e-3)
        assert result.signal == "HOLD"

    def test_composite_score_clamped_above_100(self) -> None:
        fund = _make_nonbank_score(fundamental_score=98.0)
        tech = _make_tech_signal(technical_modifier=5.0)
        result = aggregate_composite(fund, tech, None, is_bank=False)
        assert result.composite_score <= 100.0

    def test_composite_score_clamped_below_0(self) -> None:
        fund = _make_nonbank_score(fundamental_score=2.0)
        tech = _make_tech_signal(technical_modifier=-5.0)
        macro = _make_macro(sbp_policy_rate=30.0, cpi_yoy=40.0, pkr_usd=600.0)
        result = aggregate_composite(fund, tech, macro, is_bank=False)  # type: ignore[arg-type]
        assert result.composite_score >= 0.0

    def test_macro_adjustment_applied(self) -> None:
        fund = _make_nonbank_score(fundamental_score=60.0)
        # High rate: policy_adj = -5, others zero
        macro = _make_macro(sbp_policy_rate=20.0, cpi_yoy=None, pkr_usd=None)
        result = aggregate_composite(fund, None, macro, is_bank=False)  # type: ignore[arg-type]
        assert result.macro_adjustment == pytest.approx(-5.0, abs=1e-3)
        assert result.composite_score == pytest.approx(55.0, abs=1e-3)

    def test_macro_none_gives_zero_adjustment(self) -> None:
        fund = _make_nonbank_score(fundamental_score=60.0)
        result = aggregate_composite(fund, None, None, is_bank=False)
        assert result.macro_adjustment == 0.0

    def test_scored_at_is_utc_datetime(self) -> None:
        fund = _make_nonbank_score()
        result = aggregate_composite(fund, None, None, is_bank=False)
        assert result.scored_at.tzinfo is not None

    def test_sbp_policy_rate_captured(self) -> None:
        fund = _make_nonbank_score()
        macro = _make_macro(sbp_policy_rate=15.0)
        result = aggregate_composite(fund, None, macro, is_bank=False)  # type: ignore[arg-type]
        assert result.sbp_policy_rate == pytest.approx(15.0)

    def test_sbp_policy_rate_none_when_no_macro(self) -> None:
        fund = _make_nonbank_score()
        result = aggregate_composite(fund, None, None, is_bank=False)
        assert result.sbp_policy_rate is None

    def test_technical_score_captured(self) -> None:
        fund = _make_nonbank_score()
        tech = _make_tech_signal(technical_score=75.0)
        result = aggregate_composite(fund, tech, None, is_bank=False)
        assert result.technical_score == pytest.approx(75.0)

    def test_technical_score_none_when_no_signal(self) -> None:
        fund = _make_nonbank_score()
        result = aggregate_composite(fund, None, None, is_bank=False)
        assert result.technical_score is None

    def test_sector_id_stored(self) -> None:
        fund = _make_nonbank_score()
        result = aggregate_composite(fund, None, None, is_bank=False, sector_id=42)
        assert result.sector_id == 42

    def test_universe_rank_initialized_to_zero(self) -> None:
        fund = _make_nonbank_score()
        result = aggregate_composite(fund, None, None, is_bank=False)
        assert result.universe_rank == 0

    # ── Boundary tests required by acceptance criteria ────────────────────────

    def test_score_70_is_buy(self) -> None:
        fund = _make_nonbank_score(fundamental_score=70.0)
        result = aggregate_composite(fund, None, None, is_bank=False)
        assert result.composite_score == pytest.approx(70.0, abs=1e-3)
        assert result.signal == "BUY"

    def test_score_69_is_hold(self) -> None:
        fund = _make_nonbank_score(fundamental_score=69.0)
        result = aggregate_composite(fund, None, None, is_bank=False)
        assert result.composite_score == pytest.approx(69.0, abs=1e-3)
        assert result.signal == "HOLD"

    def test_score_45_is_hold(self) -> None:
        fund = _make_nonbank_score(fundamental_score=45.0)
        result = aggregate_composite(fund, None, None, is_bank=False)
        assert result.composite_score == pytest.approx(45.0, abs=1e-3)
        assert result.signal == "HOLD"

    def test_score_44_is_sell(self) -> None:
        fund = _make_nonbank_score(fundamental_score=44.0)
        result = aggregate_composite(fund, None, None, is_bank=False)
        assert result.composite_score == pytest.approx(44.0, abs=1e-3)
        assert result.signal == "SELL"


# ── rank_universe ─────────────────────────────────────────────────────────────

def _make_result(
    company_id: int,
    symbol: str,
    composite_score: float,
    sector_id: int | None = None,
) -> CompositeResult:
    """Helper to create a minimal CompositeResult for ranking tests."""
    fund = _make_nonbank_score(
        company_id=company_id, symbol=symbol, fundamental_score=composite_score
    )
    result = aggregate_composite(fund, None, None, is_bank=False, sector_id=sector_id)
    # Override composite_score to the target value to isolate ranking logic
    object.__setattr__(result, "composite_score", composite_score)
    return result


class TestRankUniverse:
    def test_empty_list_returns_empty(self) -> None:
        assert rank_universe([]) == []

    def test_single_result_gets_rank_one(self) -> None:
        fund = _make_nonbank_score(fundamental_score=65.0)
        result = aggregate_composite(fund, None, None, is_bank=False)
        ranked = rank_universe([result])
        assert ranked[0].universe_rank == 1

    def test_highest_score_gets_rank_one(self) -> None:
        r1 = _make_result(1, "AAA", 80.0)
        r2 = _make_result(2, "BBB", 60.0)
        r3 = _make_result(3, "CCC", 40.0)
        ranked = rank_universe([r2, r3, r1])  # intentionally unsorted
        by_symbol = {r.symbol: r for r in ranked}
        assert by_symbol["AAA"].universe_rank == 1
        assert by_symbol["BBB"].universe_rank == 2
        assert by_symbol["CCC"].universe_rank == 3

    def test_results_sorted_descending(self) -> None:
        r1 = _make_result(1, "AAA", 80.0)
        r2 = _make_result(2, "BBB", 60.0)
        r3 = _make_result(3, "CCC", 40.0)
        ranked = rank_universe([r3, r1, r2])
        scores = [r.composite_score for r in ranked]
        assert scores == sorted(scores, reverse=True)

    def test_tied_scores_share_average_rank(self) -> None:
        r1 = _make_result(1, "A", 70.0)
        r2 = _make_result(2, "B", 70.0)
        r3 = _make_result(3, "C", 50.0)
        ranked = rank_universe([r1, r2, r3])
        top_ranks = sorted([r.universe_rank for r in ranked if r.composite_score == 70.0])
        # scipy average: rank (1+2)/2 = 1.5 → rounds to 2 (int round)
        assert all(r == top_ranks[0] for r in top_ranks)

    def test_sector_rank_assigned_within_sector(self) -> None:
        # Two companies in sector 1, one in sector 2
        r1 = _make_result(1, "S1_HIGH", 80.0, sector_id=1)
        r2 = _make_result(2, "S1_LOW",  55.0, sector_id=1)
        r3 = _make_result(3, "S2_MID",  65.0, sector_id=2)
        ranked = rank_universe([r1, r2, r3])
        by_symbol = {r.symbol: r for r in ranked}
        assert by_symbol["S1_HIGH"].sector_rank == 1
        assert by_symbol["S1_LOW"].sector_rank == 2
        assert by_symbol["S2_MID"].sector_rank == 1

    def test_no_sector_id_leaves_sector_rank_none(self) -> None:
        r1 = _make_result(1, "A", 70.0, sector_id=None)
        r2 = _make_result(2, "B", 60.0, sector_id=None)
        ranked = rank_universe([r1, r2])
        for r in ranked:
            assert r.sector_rank is None

    def test_universe_rank_one_has_highest_composite(self) -> None:
        results = [_make_result(i, f"C{i}", float(i * 10)) for i in range(1, 6)]
        ranked = rank_universe(results)
        rank_one = next(r for r in ranked if r.universe_rank == 1)
        assert rank_one.composite_score == max(r.composite_score for r in ranked)


# ── Coverage & confidence ──────────────────────────────────────────────────────

def _coverage(present: int, missing: int) -> dict:
    metrics: dict[str, float | None] = {}
    for i in range(present):
        metrics[f"m{i}"] = 50.0
    for i in range(missing):
        metrics[f"x{i}"] = None
    return {"quality": {"metrics": metrics}}


class TestComputeCoverageFraction:
    def test_empty_payload_is_zero(self) -> None:
        assert compute_coverage_fraction({}) == 0.0

    def test_all_present(self) -> None:
        assert compute_coverage_fraction(_coverage(4, 0)) == 1.0

    def test_partial(self) -> None:
        assert compute_coverage_fraction(_coverage(3, 1)) == 0.75

    def test_counts_across_pillars(self) -> None:
        payload = {
            "quality": {"metrics": {"roe": 80.0, "roce": None}},
            "health": {"metrics": {"debt_to_equity": 60.0, "current_ratio": None}},
        }
        assert compute_coverage_fraction(payload) == 0.5


class TestComputeConfidenceTier:
    def test_none_dq_is_low(self) -> None:
        assert compute_confidence_tier(None, _coverage(4, 0), dq_min=60.0) == "LOW"

    def test_below_dq_min_is_insufficient(self) -> None:
        assert compute_confidence_tier(45.0, _coverage(4, 0), dq_min=60.0) == "INSUFFICIENT"

    def test_high_needs_dq80_and_75pct_coverage(self) -> None:
        assert compute_confidence_tier(85.0, _coverage(3, 1), dq_min=60.0) == "HIGH"

    def test_good_dq_but_thin_coverage_is_not_high(self) -> None:
        assert compute_confidence_tier(85.0, _coverage(1, 1), dq_min=60.0) == "MEDIUM"

    def test_medium_needs_dq70_and_half_coverage(self) -> None:
        assert compute_confidence_tier(72.0, _coverage(2, 2), dq_min=60.0) == "MEDIUM"

    def test_everything_else_is_low(self) -> None:
        assert compute_confidence_tier(65.0, _coverage(1, 3), dq_min=60.0) == "LOW"


class TestAggregateCompositeCoverage:
    def test_pillar_coverage_and_confidence_attached(self) -> None:
        fund = _make_nonbank_score(fundamental_score=65.0, data_quality_score=85.0)
        fund.pillar_coverage = _coverage(4, 0)
        result = aggregate_composite(fund, None, None, is_bank=False)
        assert result.pillar_coverage == fund.pillar_coverage
        assert result.confidence == "HIGH"

    def test_insufficient_dq_suppresses_signal_and_confidence(self) -> None:
        fund = _make_nonbank_score(fundamental_score=80.0, data_quality_score=10.0)
        fund.pillar_coverage = _coverage(4, 0)
        result = aggregate_composite(fund, None, None, is_bank=False)
        assert result.signal == "INSUFFICIENT_RELIABLE_DATA"
        assert result.confidence == "INSUFFICIENT"

    def test_missing_coverage_defaults_to_empty_dict(self) -> None:
        fund = _make_nonbank_score(fundamental_score=65.0)
        result = aggregate_composite(fund, None, None, is_bank=False)
        assert result.pillar_coverage == {}
