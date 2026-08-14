"""Unit tests for app/analysis/fundamental_nonbank.py — all acceptance criteria."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from app.analysis.fundamental_nonbank import (
    FundamentalScore,
    RejectionReason,
    _check_hard_disqualifiers,
    _compute_data_quality_score,
    _is_one_off_earnings,
    _percentile_ranks,
    _weighted_subscore,
    _winsorize,
    build_pillar_coverage,
    score_single,
    score_universe,
)

# ── Fixture helpers ────────────────────────────────────────────────────────────
# The scorer accesses fields via getattr(), so a SimpleNamespace duck-types
# AnnualFundamental for unit testing purposes without needing a DB session.

def _make_fund(
    company_id: int,
    fiscal_year: int = 2023,
    *,
    roe: float | None = 15.0,
    roce: float | None = 12.0,
    net_margin: float | None = 10.0,
    roa: float | None = 8.0,
    pe_ratio: float | None = 10.0,
    pb_ratio: float | None = 1.5,
    ev_ebitda: float | None = 7.0,
    dividend_yield: float | None = 4.0,
    revenue_growth_yoy: float | None = 5.0,
    earnings_growth_yoy: float | None = 5.0,
    current_ratio: float | None = 1.5,
    debt_to_equity: float | None = 0.5,
    interest_coverage: float | None = 5.0,
    # Gate fields: None = absent (gates skip on None, so existing tests are unaffected)
    total_equity: float | None = None,
    revenue: float | None = None,
    net_profit: float | None = None,
) -> Any:
    """Return a duck-typed fund stub readable by score_universe()."""
    def _d(val: float | None) -> Decimal | None:
        return Decimal(str(val)) if val is not None else None

    return SimpleNamespace(
        company_id=company_id,
        fiscal_year=fiscal_year,
        roe=_d(roe),
        roce=_d(roce),
        net_margin=_d(net_margin),
        roa=_d(roa),
        pe_ratio=_d(pe_ratio),
        pb_ratio=_d(pb_ratio),
        ev_ebitda=_d(ev_ebitda),
        dividend_yield=_d(dividend_yield),
        revenue_growth_yoy=_d(revenue_growth_yoy),
        earnings_growth_yoy=_d(earnings_growth_yoy),
        current_ratio=_d(current_ratio),
        debt_to_equity=_d(debt_to_equity),
        interest_coverage=_d(interest_coverage),
        total_equity=_d(total_equity),
        revenue=_d(revenue),
        net_profit=_d(net_profit),
    )


def _make_universe(n: int = 50) -> list[AnnualFundamental]:
    """Generate a universe of n companies with linearly spread metric values.

    Company 1 has the worst metrics; company n has the best.
    """
    funds = []
    for i in range(1, n + 1):
        ratio = (i - 1) / max(n - 1, 1)  # 0.0 (worst) → 1.0 (best)
        funds.append(
            _make_fund(
                company_id=i,
                roe=5.0 + ratio * 30.0,         # 5 → 35
                roce=4.0 + ratio * 20.0,         # 4 → 24
                net_margin=2.0 + ratio * 25.0,   # 2 → 27
                roa=1.0 + ratio * 15.0,          # 1 → 16
                pe_ratio=30.0 - ratio * 20.0,    # 30 → 10 (lower is better)
                pb_ratio=5.0 - ratio * 3.5,      # 5 → 1.5 (lower is better)
                ev_ebitda=20.0 - ratio * 12.0,   # 20 → 8 (lower is better)
                dividend_yield=1.0 + ratio * 6.0,  # 1 → 7 (higher is better)
                revenue_growth_yoy=-5.0 + ratio * 25.0,   # -5 → 20
                earnings_growth_yoy=-10.0 + ratio * 30.0, # -10 → 20
                current_ratio=0.8 + ratio * 2.2,  # 0.8 → 3.0
                debt_to_equity=3.0 - ratio * 2.5, # 3.0 → 0.5 (lower is better)
                interest_coverage=1.0 + ratio * 9.0,  # 1 → 10
            )
        )
    return funds


# ── AC 1: 50-company universe → 50 FundamentalScores ─────────────────────────

class TestScoreUniverseSize:
    def test_returns_50_scores_for_50_companies(self) -> None:
        universe = _make_universe(50)
        results = score_universe(universe)
        assert len(results) == 50

    def test_all_company_ids_present(self) -> None:
        universe = _make_universe(50)
        results = score_universe(universe)
        result_ids = {r.company_id for r in results}
        expected_ids = {f.company_id for f in universe}
        assert result_ids == expected_ids

    def test_universe_size_field_correct(self) -> None:
        universe = _make_universe(50)
        results = score_universe(universe)
        assert all(r.universe_size == 50 for r in results)

    def test_empty_universe_returns_empty(self) -> None:
        assert score_universe([]) == []

    def test_single_company_returns_one_score(self) -> None:
        fund = _make_fund(company_id=1)
        results = score_universe([fund])
        assert len(results) == 1
        assert results[0].company_id == 1


# ── AC 2: Best company gets quality_score near 100 ────────────────────────────

class TestBestWorstQualityScore:
    def test_best_roe_roce_margin_gets_high_quality_score(self) -> None:
        universe = _make_universe(50)
        results = score_universe(universe)
        # Company 50 has the highest ROE/ROCE/margin/ROA
        best = next(r for r in results if r.company_id == 50)
        assert best.quality_score >= 90.0, (
            f"Expected quality_score >= 90 for best company, got {best.quality_score}"
        )

    # ── AC 3: Worst ratios gets quality_score near 0 ──────────────────────────

    def test_worst_ratios_get_low_quality_score(self) -> None:
        universe = _make_universe(50)
        results = score_universe(universe)
        # Company 1 has the lowest ROE/ROCE/margin/ROA
        worst = next(r for r in results if r.company_id == 1)
        assert worst.quality_score <= 10.0, (
            f"Expected quality_score <= 10 for worst company, got {worst.quality_score}"
        )

    def test_best_scores_higher_than_worst(self) -> None:
        universe = _make_universe(50)
        results = score_universe(universe)
        best = next(r for r in results if r.company_id == 50)
        worst = next(r for r in results if r.company_id == 1)
        assert best.quality_score > worst.quality_score
        assert best.fundamental_score > worst.fundamental_score


# ── AC 4: Missing P/E → company not excluded, others still scored ─────────────

class TestMissingMetricHandling:
    def test_missing_pe_does_not_exclude_company(self) -> None:
        universe = _make_universe(10)
        # Remove P/E from company 5
        universe[4] = _make_fund(company_id=5, pe_ratio=None)
        results = score_universe(universe)
        assert len(results) == 10
        missing_pe = next(r for r in results if r.company_id == 5)
        # Should still have a valuation score (from pb, ev_ebitda, dividend_yield)
        assert missing_pe.valuation_score > 0.0

    def test_missing_pe_valuation_score_uses_remaining_metrics(self) -> None:
        # Two identical companies except one lacks P/E — both should score
        fund_a = _make_fund(company_id=1, pe_ratio=10.0, pb_ratio=1.5,
                            ev_ebitda=7.0, dividend_yield=4.0)
        fund_b = _make_fund(company_id=2, pe_ratio=None, pb_ratio=1.5,
                            ev_ebitda=7.0, dividend_yield=4.0)
        universe = [fund_a, fund_b]
        results = score_universe(universe)
        score_b = next(r for r in results if r.company_id == 2)
        assert score_b.valuation_score > 0.0

    def test_all_quality_metrics_missing_gets_fallback_score(self) -> None:
        fund = _make_fund(
            company_id=99,
            roe=None, roce=None, net_margin=None, roa=None,
        )
        results = score_universe([fund])
        assert results[0].quality_score == 50.0  # fallback for fully missing

    def test_missing_growth_consistency_does_not_zero_growth_score(self) -> None:
        """Single row per company → consistency always NaN, growth uses rev+earn only.

        With only two active metrics (revenue_growth_yoy + earnings_growth_yoy),
        scores form a 0-100 spread.  The best company should approach 100 and
        the worst should approach 0 — no company is stuck at exactly 50 due to
        missing consistency.
        """
        universe = _make_universe(20)
        results = score_universe(universe)
        scores = [r.growth_score for r in results]
        # Spread confirms active metrics are being used (not uniform 50 fallback)
        assert max(scores) > 80.0
        assert min(scores) < 20.0

    def test_multiple_none_metrics_all_handled(self) -> None:
        universe = _make_universe(5)
        # Company 3 has many Nones
        universe[2] = _make_fund(
            company_id=3,
            roe=None, pe_ratio=None, current_ratio=None,
        )
        results = score_universe(universe)
        co3 = next(r for r in results if r.company_id == 3)
        # All sub-scores must be finite and in range
        assert 0.0 <= co3.quality_score <= 100.0
        assert 0.0 <= co3.valuation_score <= 100.0
        assert 0.0 <= co3.health_score <= 100.0


# ── AC 5: All fundamental_scores in 0–100 ─────────────────────────────────────

class TestScoreRange:
    def test_fundamental_scores_in_range(self) -> None:
        universe = _make_universe(50)
        results = score_universe(universe)
        for r in results:
            assert 0.0 <= r.fundamental_score <= 100.0, (
                f"company_id={r.company_id} fundamental_score={r.fundamental_score} out of range"
            )

    def test_subscore_ranges(self) -> None:
        universe = _make_universe(50)
        results = score_universe(universe)
        for r in results:
            assert 0.0 <= r.quality_score <= 100.0
            assert 0.0 <= r.valuation_score <= 100.0
            assert 0.0 <= r.growth_score <= 100.0
            assert 0.0 <= r.health_score <= 100.0

    def test_extreme_values_clamped_to_range(self) -> None:
        # Ensure clamping works even for contrived inputs
        universe = [
            _make_fund(1, roe=1000.0, roce=1000.0, net_margin=1000.0, roa=1000.0,
                       pe_ratio=0.001, pb_ratio=0.001, ev_ebitda=0.001,
                       dividend_yield=1000.0, revenue_growth_yoy=1000.0,
                       earnings_growth_yoy=1000.0, current_ratio=1000.0,
                       debt_to_equity=0.001, interest_coverage=1000.0),
            _make_fund(2, roe=-1000.0, roce=-1000.0, net_margin=-1000.0, roa=-1000.0,
                       pe_ratio=99999.0, pb_ratio=99999.0, ev_ebitda=99999.0,
                       dividend_yield=0.0, revenue_growth_yoy=-1000.0,
                       earnings_growth_yoy=-1000.0, current_ratio=0.0,
                       debt_to_equity=99999.0, interest_coverage=-1000.0),
        ]
        results = score_universe(universe)
        for r in results:
            assert 0.0 <= r.fundamental_score <= 100.0


# ── AC 6: universe_rank 1-indexed, no ties via 'average' method ───────────────

class TestUniverseRank:
    def test_universe_rank_starts_at_1(self) -> None:
        universe = _make_universe(10)
        results = score_universe(universe)
        ranks = [r.universe_rank for r in results]
        assert 1 in ranks

    def test_universe_rank_does_not_exceed_universe_size(self) -> None:
        universe = _make_universe(10)
        results = score_universe(universe)
        for r in results:
            assert 1 <= r.universe_rank <= 10

    def test_best_company_has_rank_1(self) -> None:
        universe = _make_universe(50)
        results = score_universe(universe)
        # Results are sorted descending, so first entry = best = rank 1
        assert results[0].universe_rank == 1

    def test_rank_uses_average_method_for_ties(self) -> None:
        """Identical companies → identical scores → tied ranks via average."""
        funds = [_make_fund(i) for i in range(1, 4)]  # all identical metrics
        results = score_universe(funds)
        ranks = [r.universe_rank for r in results]
        # All three tie → average rank = (1+2+3)/3 = 2.0, rounded to 2
        assert all(r == 2 for r in ranks)

    def test_sorted_descending_by_fundamental_score(self) -> None:
        universe = _make_universe(50)
        results = score_universe(universe)
        scores = [r.fundamental_score for r in results]
        assert scores == sorted(scores, reverse=True)


# ── AC 7: Ranking inversion, None handling, weight application ────────────────

class TestRankingInversion:
    def test_lower_pe_gets_higher_valuation_percentile(self) -> None:
        """Company with lower P/E should rank higher on valuation."""
        low_pe = _make_fund(1, pe_ratio=5.0, pb_ratio=1.5, ev_ebitda=7.0,
                            dividend_yield=4.0)
        high_pe = _make_fund(2, pe_ratio=50.0, pb_ratio=1.5, ev_ebitda=7.0,
                             dividend_yield=4.0)
        results = score_universe([low_pe, high_pe])
        s_low = next(r for r in results if r.company_id == 1)
        s_high = next(r for r in results if r.company_id == 2)
        assert s_low.valuation_score > s_high.valuation_score

    def test_lower_debt_equity_gets_higher_health_score(self) -> None:
        low_de = _make_fund(1, debt_to_equity=0.2)
        high_de = _make_fund(2, debt_to_equity=5.0)
        results = score_universe([low_de, high_de])
        s_low = next(r for r in results if r.company_id == 1)
        s_high = next(r for r in results if r.company_id == 2)
        assert s_low.health_score > s_high.health_score

    def test_higher_dividend_yield_not_inverted(self) -> None:
        """Dividend yield is not inverted — higher yield = higher valuation score."""
        low_yield = _make_fund(1, pe_ratio=10.0, pb_ratio=1.5, ev_ebitda=7.0,
                               dividend_yield=1.0)
        high_yield = _make_fund(2, pe_ratio=10.0, pb_ratio=1.5, ev_ebitda=7.0,
                                dividend_yield=8.0)
        results = score_universe([low_yield, high_yield])
        s_low = next(r for r in results if r.company_id == 1)
        s_high = next(r for r in results if r.company_id == 2)
        assert s_high.valuation_score > s_low.valuation_score

    def test_weight_application_quality(self) -> None:
        """ROE (weight 35%) should dominate quality_score more than ROA (15%)."""
        # Company A: excellent ROE, poor everything else
        # Company B: poor ROE, excellent everything else — but A should win quality
        # net_margin capped at 55.0 (below the 60% plausibility gate threshold)
        fund_a = _make_fund(1, roe=100.0, roce=1.0, net_margin=1.0, roa=1.0)
        fund_b = _make_fund(2, roe=1.0, roce=55.0, net_margin=55.0, roa=55.0)
        # fund_a: roe-percentile=100 (weight 0.35), others=0 → score = 35/1.0 = 35
        # fund_b: roe-percentile=0 (weight 0.35), others=100 → score = 65/1.0 = 65
        # So fund_b should have higher quality_score despite lower ROE
        results = score_universe([fund_a, fund_b])
        s_a = next(r for r in results if r.company_id == 1)
        s_b = next(r for r in results if r.company_id == 2)
        assert s_b.quality_score > s_a.quality_score

    def test_none_metric_excluded_from_ranking_pool(self) -> None:
        """A None metric does not drag down the pool — pool size is n_valid."""
        # 5 companies: company 3 has pe_ratio=None
        # The P/E ranking pool has 4 members; company 3 is excluded from it
        funds = []
        for i in range(1, 6):
            pe = None if i == 3 else float(i * 5)
            funds.append(_make_fund(i, pe_ratio=pe))
        results = score_universe(funds)
        co3 = next(r for r in results if r.company_id == 3)
        # co3's valuation_score derived from pb, ev_ebitda, dividend_yield only
        assert co3.valuation_score > 0.0


# ── score_single tests ────────────────────────────────────────────────────────

class TestScoreSingle:
    def test_score_single_returns_same_result_as_universe(self) -> None:
        universe = _make_universe(20)
        target = universe[9]  # company_id=10
        full_results = score_universe(universe)
        expected = next(r for r in full_results if r.company_id == target.company_id)
        single = score_single(target, universe)
        assert single.company_id == expected.company_id
        assert abs(single.fundamental_score - expected.fundamental_score) < 1e-6

    def test_score_single_adds_company_if_not_in_universe(self) -> None:
        universe = _make_universe(10)
        new_company = _make_fund(company_id=999, roe=20.0)
        result = score_single(new_company, universe)
        assert result.company_id == 999
        assert result.universe_size == 11  # 10 + the new one

    def test_score_single_company_already_in_universe(self) -> None:
        universe = _make_universe(10)
        target = universe[0]
        result = score_single(target, universe)
        assert result.universe_size == 10  # not doubled


# ── _percentile_ranks unit tests ──────────────────────────────────────────────

class TestPercentileRanks:
    def test_two_values_min_gets_zero_max_gets_100(self) -> None:
        vals = np.array([1.0, 2.0])
        ranks = _percentile_ranks(vals)
        assert ranks[0] == pytest.approx(0.0)
        assert ranks[1] == pytest.approx(100.0)

    def test_invert_min_gets_100_max_gets_zero(self) -> None:
        vals = np.array([1.0, 2.0])
        ranks = _percentile_ranks(vals, invert=True)
        assert ranks[0] == pytest.approx(100.0)
        assert ranks[1] == pytest.approx(0.0)

    def test_nan_inputs_produce_nan_outputs(self) -> None:
        vals = np.array([1.0, np.nan, 3.0])
        ranks = _percentile_ranks(vals)
        assert np.isnan(ranks[1])
        assert not np.isnan(ranks[0])
        assert not np.isnan(ranks[2])

    def test_single_value_gets_50(self) -> None:
        vals = np.array([42.0])
        ranks = _percentile_ranks(vals)
        assert ranks[0] == pytest.approx(50.0)

    def test_all_nan_returns_all_nan(self) -> None:
        vals = np.array([np.nan, np.nan])
        ranks = _percentile_ranks(vals)
        assert np.all(np.isnan(ranks))

    def test_tied_values_average_method(self) -> None:
        vals = np.array([1.0, 1.0, 2.0])
        ranks = _percentile_ranks(vals)
        # Ranks via average: 1.0 ties → average rank 1.5, 2.0 → rank 3
        # percentiles: (1.5-1)/(3-1)*100=25, (3-1)/(3-1)*100=100
        assert ranks[0] == pytest.approx(ranks[1])  # both 1.0 → same pct
        assert ranks[2] == pytest.approx(100.0)


# ── _weighted_subscore unit tests ─────────────────────────────────────────────

class TestWeightedSubscore:
    def test_all_metrics_present(self) -> None:
        pcts = {"a": 80.0, "b": 60.0}
        weights = {"a": 0.6, "b": 0.4}
        score = _weighted_subscore(pcts, weights)
        assert score == pytest.approx(72.0)  # 80*0.6 + 60*0.4

    def test_one_metric_missing_renormalizes(self) -> None:
        pcts = {"a": 80.0, "b": None}  # b missing
        weights = {"a": 0.6, "b": 0.4}
        score = _weighted_subscore(pcts, weights)
        # Only a available with weight 0.6 → renormalized to 1.0 → score = 80
        assert score == pytest.approx(80.0)

    def test_all_missing_returns_50(self) -> None:
        pcts = {"a": None, "b": None}
        weights = {"a": 0.5, "b": 0.5}
        assert _weighted_subscore(pcts, weights) == pytest.approx(50.0)

    def test_weights_renormalized_correctly(self) -> None:
        pcts = {"a": 100.0, "b": 0.0, "c": None}
        weights = {"a": 0.5, "b": 0.3, "c": 0.2}
        score = _weighted_subscore(pcts, weights)
        # a=100*0.5=50, b=0*0.3=0, total_weight=0.8 → 50/0.8 = 62.5
        assert score == pytest.approx(62.5)


# ══════════════════════════════════════════════════════════════════════════════
# Regression fixtures — scoring hygiene (Phase 2)
# ══════════════════════════════════════════════════════════════════════════════
#
# META fixture: MetaTech Trading Limited, FY2019–FY2023 actual (approximate).
# All five fiscal years shown; only the latest (FY2023) is used for scoring.
# Expected outcome: gate rejected BEFORE scoring (NEG_EQUITY or MARGIN_IMPLAUSIBLE).
# Acceptance criterion: META must NEVER appear in score_universe() output with
# any rating, and must NEVER receive a BUY, HOLD, or SELL signal.
#
# Healthy fixture: a normal mid/large-cap with complete, plausible data.
# Expected outcome: passes all gates, receives a normal signal.
# ─────────────────────────────────────────────────────────────────────────────

def _make_meta_fund(fiscal_year: int = 2023) -> Any:
    """META (MetaTech Trading Ltd) FY2023 — degenerate shell company data.

    Key degenerate values (from task spec):
      - revenue ≈ 1 (effectively zero operating revenue)
      - net_profit = 75  →  net_margin ≈ 14,684%  (one-off write-back)
      - pe_ratio = 1.07  (low price ÷ non-recurring EPS, meaningless)
      - pb_ratio = −41.23  (NEGATIVE book equity → balance-sheet insolvent)
      - roa, debt_to_equity, current_ratio: all missing (broken balance sheet)
      - EPS swings: −2.77 → 83.00 → −15.85 → 0.21 → 10.06 (noise)
    """
    def _d(val: float | None) -> Decimal | None:
        return Decimal(str(val)) if val is not None else None

    return SimpleNamespace(
        company_id=9999,
        fiscal_year=fiscal_year,
        # Income Statement (PKR millions — revenue ≈ 1, profit = 75 = one-off)
        revenue=_d(1.0),
        net_profit=_d(75.0),
        total_equity=_d(-41.23),  # negative book equity → NEG_EQUITY gate
        # Ratios
        roe=_d(None),             # undefined / missing
        roce=_d(None),
        net_margin=_d(14684.0),   # 75 / 1 × 100 → MARGIN_IMPLAUSIBLE gate
        roa=_d(None),             # missing
        pe_ratio=_d(1.07),
        pb_ratio=_d(-41.23),      # negative → meaningless inversion
        ev_ebitda=_d(None),
        dividend_yield=_d(None),
        revenue_growth_yoy=_d(None),
        earnings_growth_yoy=_d(21818.0),   # -2.77 → 83.00 swing
        current_ratio=_d(None),   # missing
        debt_to_equity=_d(None),  # missing
        interest_coverage=_d(None),
    )


def _make_healthy_fund(company_id: int = 8888) -> Any:
    """A healthy mid/large-cap with complete, plausible fundamentals.

    Modelled on a typical PSX blue-chip (cement / fertiliser sector):
      - Positive and substantial book equity
      - Revenue well above the PKR 100M floor
      - Net margin in normal range (15%)
      - All five core ratios present
    """
    return _make_fund(
        company_id=company_id,
        fiscal_year=2023,
        roe=18.0,
        roce=14.0,
        net_margin=15.0,
        roa=10.0,
        pe_ratio=8.0,
        pb_ratio=1.2,
        ev_ebitda=6.0,
        dividend_yield=5.0,
        revenue_growth_yoy=8.0,
        earnings_growth_yoy=12.0,
        current_ratio=1.8,
        debt_to_equity=0.4,
        interest_coverage=6.0,
        total_equity=25_000_000_000.0,   # PKR 25B positive equity
        revenue=10_000_000_000.0,        # PKR 10B revenue — well above floor
        net_profit=1_500_000_000.0,      # PKR 1.5B profit
    )


class TestHardDisqualifiers:
    """Unit tests for _check_hard_disqualifiers() — each gate in isolation."""

    _DEFAULTS = dict(
        min_revenue=100.0,  # millions PKR
        max_net_margin_pct=60.0,
        min_net_margin_pct=-100.0,
        max_missing_core_ratios=3,
    )

    def test_neg_equity_triggers_neg_equity_gate(self) -> None:
        record = _make_meta_fund()
        reason = _check_hard_disqualifiers(record, **self._DEFAULTS)
        assert reason == RejectionReason.NEG_EQUITY

    def test_zero_equity_not_rejected(self) -> None:
        # Zero equity is unusual but not negative — gate should not fire
        record = _make_fund(1, total_equity=0.0, revenue=500_000_000.0)
        reason = _check_hard_disqualifiers(record, **self._DEFAULTS)
        assert reason is None

    def test_none_equity_not_rejected(self) -> None:
        # Missing equity = unknown — do not reject (gate skips on None)
        record = _make_fund(1, total_equity=None, revenue=500_000_000.0)
        reason = _check_hard_disqualifiers(record, **self._DEFAULTS)
        assert reason is None

    def test_below_revenue_floor_triggers(self) -> None:
        record = _make_fund(1, revenue=50.0)  # PKR 50M < 100M floor (millions unit)
        reason = _check_hard_disqualifiers(record, **self._DEFAULTS)
        assert reason == RejectionReason.BELOW_REV_FLOOR

    def test_none_revenue_triggers_missing_revenue_gate(self) -> None:
        record = _make_fund(1, revenue=None)
        reason = _check_hard_disqualifiers(record, **self._DEFAULTS)
        assert reason == RejectionReason.MISSING_REVENUE

    def test_margin_implausible_high_triggers(self) -> None:
        record = _make_fund(1, net_margin=14684.0, revenue=500_000_000.0)
        reason = _check_hard_disqualifiers(record, **self._DEFAULTS)
        assert reason == RejectionReason.MARGIN_IMPLAUSIBLE

    def test_margin_implausible_below_minus100_triggers(self) -> None:
        record = _make_fund(1, net_margin=-120.0, revenue=500_000_000.0)
        reason = _check_hard_disqualifiers(record, **self._DEFAULTS)
        assert reason == RejectionReason.MARGIN_IMPLAUSIBLE

    def test_margin_at_boundary_accepted(self) -> None:
        # Exactly at boundary is acceptable
        record = _make_fund(1, net_margin=60.0, revenue=500_000_000.0)
        reason = _check_hard_disqualifiers(record, **self._DEFAULTS)
        assert reason is None

    def test_too_many_missing_triggers_when_4_core_ratios_absent(self) -> None:
        record = _make_fund(
            1,
            roe=None, roa=None, debt_to_equity=None, current_ratio=None,
            net_margin=10.0,  # only net_margin present → 4 missing
            revenue=500_000_000.0,
        )
        reason = _check_hard_disqualifiers(record, **self._DEFAULTS)
        assert reason == RejectionReason.TOO_MANY_MISSING

    def test_exactly_3_missing_not_rejected(self) -> None:
        # max_missing_core_ratios=3 means reject if STRICTLY MORE THAN 3 missing
        record = _make_fund(
            1,
            roe=15.0, roa=None, debt_to_equity=None, current_ratio=None,
            net_margin=10.0,  # 3 missing — should NOT trigger
            revenue=500_000_000.0,
        )
        reason = _check_hard_disqualifiers(record, **self._DEFAULTS)
        assert reason is None

    def test_healthy_company_passes_all_gates(self) -> None:
        record = _make_healthy_fund()
        reason = _check_hard_disqualifiers(record, **self._DEFAULTS)
        assert reason is None


class TestOneOffEarnings:
    """Unit tests for _is_one_off_earnings()."""

    def test_meta_flagged_as_one_off(self) -> None:
        # revenue=1, net_profit=75 → |75| > 2 * |1| → one-off
        record = _make_meta_fund()
        assert _is_one_off_earnings(record, ratio=2.0) is True

    def test_normal_company_not_one_off(self) -> None:
        # revenue=10B, net_profit=1.5B → ratio=0.15 < 2 → not one-off
        record = _make_healthy_fund()
        assert _is_one_off_earnings(record, ratio=2.0) is False

    def test_none_revenue_not_one_off(self) -> None:
        record = _make_fund(1, net_profit=100.0, revenue=None)
        assert _is_one_off_earnings(record, ratio=2.0) is False

    def test_none_net_profit_not_one_off(self) -> None:
        record = _make_fund(1, net_profit=None, revenue=500_000_000.0)
        assert _is_one_off_earnings(record, ratio=2.0) is False


class TestWinsorize:
    """Unit tests for _winsorize()."""

    def test_clips_upper_outlier(self) -> None:
        import numpy as np
        arr = np.array([1.0, 2.0, 3.0, 4.0, 1000.0])
        result = _winsorize(arr, lower_pct=1.0, upper_pct=99.0)
        assert result[-1] < 1000.0  # outlier was clipped

    def test_nan_values_unchanged(self) -> None:
        import numpy as np
        arr = np.array([1.0, np.nan, 3.0])
        result = _winsorize(arr, lower_pct=1.0, upper_pct=99.0)
        assert np.isnan(result[1])

    def test_single_valid_entry_unchanged(self) -> None:
        import numpy as np
        arr = np.array([42.0, np.nan])
        result = _winsorize(arr, lower_pct=1.0, upper_pct=99.0)
        assert result[0] == pytest.approx(42.0)


class TestDataQualityScore:
    """Unit tests for _compute_data_quality_score()."""

    def test_perfect_score_all_present_plausible_current(self) -> None:
        record = _make_healthy_fund()
        score = _compute_data_quality_score(
            record, is_one_off=False, margin_implausible=False, current_year=2023
        )
        assert score == pytest.approx(100.0)

    def test_one_off_reduces_plausibility_component(self) -> None:
        record = _make_healthy_fund()
        score_normal = _compute_data_quality_score(
            record, is_one_off=False, margin_implausible=False, current_year=2023
        )
        score_one_off = _compute_data_quality_score(
            record, is_one_off=True, margin_implausible=False, current_year=2023
        )
        assert score_one_off < score_normal

    def test_stale_data_reduces_recency_component(self) -> None:
        record = _make_healthy_fund()  # fiscal_year=2023
        score_fresh = _compute_data_quality_score(
            record, is_one_off=False, margin_implausible=False, current_year=2023
        )
        score_stale = _compute_data_quality_score(
            record, is_one_off=False, margin_implausible=False, current_year=2028
        )
        assert score_stale < score_fresh


# ── AC: META regression — must never receive a buy rating ─────────────────────

class TestMetaRegression:
    """Acceptance-criterion regression tests for META (MetaTech Trading Ltd).

    META has:
      - Negative book equity (P/B = −41.23) → NEG_EQUITY gate fires
      - Net margin 14,684% → MARGIN_IMPLAUSIBLE gate fires
      - Missing ROA, D/E, Current Ratio
      - Revenue ≈ 1 (below PKR 100M floor) → BELOW_REV_FLOOR gate fires

    Expected: META is rejected at the hard gate and does NOT appear in the
    score_universe() output at all — no score, no signal of any kind.
    """

    def _universe_with_meta(self) -> list[Any]:
        """10 healthy companies + META."""
        return _make_universe(10) + [_make_meta_fund()]

    def test_meta_absent_from_score_universe_output(self) -> None:
        universe = self._universe_with_meta()
        results = score_universe(universe)
        meta_ids = [r for r in results if r.company_id == 9999]
        assert meta_ids == [], (
            f"META must be rejected at the hard gate and absent from scoring output, "
            f"but got: {meta_ids}"
        )

    def test_meta_never_receives_buy_signal(self) -> None:
        universe = self._universe_with_meta()
        results = score_universe(universe)
        buy_signals = [r for r in results if r.company_id == 9999 and r.signal == "BUY"]
        assert buy_signals == [], "META must never receive a BUY signal"

    def test_healthy_companies_unaffected_by_meta_in_universe(self) -> None:
        """META's degenerate metrics must not pollute the healthy companies' scores."""
        universe_clean = _make_universe(10)
        universe_with_meta = _make_universe(10) + [_make_meta_fund()]

        clean_scores = {r.company_id: r.fundamental_score for r in score_universe(universe_clean)}
        with_meta_scores = {
            r.company_id: r.fundamental_score for r in score_universe(universe_with_meta)
            if r.company_id != 9999
        }

        for cid in clean_scores:
            assert cid in with_meta_scores
            # Scores may shift slightly due to ranking context, but not dramatically
            assert abs(clean_scores[cid] - with_meta_scores[cid]) < 15.0, (
                f"Company {cid} score shifted too much when META added: "
                f"{clean_scores[cid]:.1f} → {with_meta_scores[cid]:.1f}"
            )


class TestHealthyLargeCapPassesAllGates:
    """AC: A healthy large-cap must pass all gates and produce a valid score."""

    def test_healthy_company_scored_and_present(self) -> None:
        record = _make_healthy_fund(company_id=1)
        results = score_universe([record])
        assert len(results) == 1
        assert results[0].company_id == 1

    def test_healthy_company_signal_not_insufficient(self) -> None:
        # A complete, plausible record must never produce INSUFFICIENT_RELIABLE_DATA
        # at the fundamental layer (the composite layer applies that override, but
        # a healthy company's data_quality_score should be above 60).
        record = _make_healthy_fund(company_id=1)
        results = score_universe([record])
        assert results[0].data_quality_score >= 60.0, (
            f"Healthy company should have data_quality_score >= 60, "
            f"got {results[0].data_quality_score}"
        )

    def test_healthy_company_in_universe_with_peers(self) -> None:
        universe = _make_universe(10) + [_make_healthy_fund(company_id=999)]
        results = score_universe(universe)
        healthy = next((r for r in results if r.company_id == 999), None)
        assert healthy is not None, "Healthy company must appear in scored output"
        # FundamentalScore has no signal — signal is assigned by the composite layer.
        # Verify the data_quality_score is sufficient for a normal rating.
        assert healthy.data_quality_score >= 60.0, (
            f"Healthy company in universe with peers should have data_quality_score >= 60, "
            f"got {healthy.data_quality_score}"
        )


# ── Pillar coverage metadata ──────────────────────────────────────────────────

class TestBuildPillarCoverage:
    def test_rounds_percentiles_and_keeps_none(self) -> None:
        payload = build_pillar_coverage(
            {"quality": {"roe": 87.6543, "roce": None}}
        )
        assert payload == {"quality": {"metrics": {"roe": 87.7, "roce": None}}}

    def test_empty_input(self) -> None:
        assert build_pillar_coverage({}) == {}


class TestScoreUniversePillarCoverage:
    def test_every_result_carries_coverage(self) -> None:
        results = score_universe(_make_universe(10))
        for r in results:
            assert set(r.pillar_coverage.keys()) == {
                "quality",
                "valuation",
                "growth",
                "health",
            }

    def test_missing_metric_reported_as_none(self) -> None:
        universe = _make_universe(10)
        # Blank one metric on the first record
        universe[0].current_ratio = None
        results = score_universe(universe)
        target = next(r for r in results if r.company_id == universe[0].company_id)
        assert target.pillar_coverage["health"]["metrics"]["current_ratio"] is None

    def test_present_metric_has_percentile(self) -> None:
        results = score_universe(_make_universe(10))
        value = results[0].pillar_coverage["quality"]["metrics"]["roe"]
        assert value is not None
        assert 0.0 <= value <= 100.0
