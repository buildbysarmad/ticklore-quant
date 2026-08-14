"""Unit tests for app/analysis/fundamental_bank.py — acceptance criteria 6, 7, 8."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from app.analysis.fundamental_bank import (
    BankFundamentalScore,
    _compute_data_quality_score,
    _percentile_ranks,
    _weighted_subscore,
    score_bank_single,
    score_bank_universe,
)
from app.analysis.composite import aggregate_composite
from app.core.config import settings


# ── Fixture helpers ────────────────────────────────────────────────────────────

def _make_bank(
    company_id: int,
    fiscal_year: int = 2023,
    *,
    # BankMetric fields
    nim: float | None = 4.5,
    cost_to_income: float | None = 55.0,
    npl_ratio: float | None = 7.0,
    provision_coverage: float | None = 85.0,
    car: float | None = 15.0,
    casa_ratio: float | None = 45.0,
    advances: float | None = 900_000_000.0,
    deposits: float | None = 1_800_000_000.0,
    # AnnualFundamental fields
    roe: float | None = 18.0,
    pb_ratio: float | None = 1.2,
    pe_ratio: float | None = 8.0,
    dividend_yield: float | None = 5.0,
) -> Any:
    def _d(v: float | None) -> Decimal | None:
        return Decimal(str(v)) if v is not None else None

    return SimpleNamespace(
        company_id=company_id,
        fiscal_year=fiscal_year,
        nim=_d(nim),
        cost_to_income=_d(cost_to_income),
        npl_ratio=_d(npl_ratio),
        provision_coverage=_d(provision_coverage),
        car=_d(car),
        casa_ratio=_d(casa_ratio),
        advances=_d(advances),
        deposits=_d(deposits),
        roe=_d(roe),
        pb_ratio=_d(pb_ratio),
        pe_ratio=_d(pe_ratio),
        dividend_yield=_d(dividend_yield),
    )


# ── _percentile_ranks (shared helper) ─────────────────────────────────────────

class TestPercentileRanks:
    def test_three_values_normal(self) -> None:
        arr = np.array([10.0, 20.0, 30.0])
        result = _percentile_ranks(arr)
        assert result[0] == pytest.approx(0.0)
        assert result[1] == pytest.approx(50.0)
        assert result[2] == pytest.approx(100.0)

    def test_invert(self) -> None:
        arr = np.array([10.0, 20.0, 30.0])
        result = _percentile_ranks(arr, invert=True)
        assert result[0] == pytest.approx(100.0)
        assert result[2] == pytest.approx(0.0)

    def test_nan_passthrough(self) -> None:
        arr = np.array([10.0, np.nan, 30.0])
        result = _percentile_ranks(arr)
        assert np.isnan(result[1])
        assert not np.isnan(result[0])
        assert not np.isnan(result[2])

    def test_single_valid_gets_50(self) -> None:
        arr = np.array([np.nan, 42.0, np.nan])
        result = _percentile_ranks(arr)
        assert result[1] == pytest.approx(50.0)

    def test_all_nan(self) -> None:
        arr = np.array([np.nan, np.nan])
        result = _percentile_ranks(arr)
        assert all(np.isnan(result))


# ── _weighted_subscore ────────────────────────────────────────────────────────

class TestWeightedSubscore:
    def test_all_available(self) -> None:
        pcts = {"a": 60.0, "b": 80.0}
        weights = {"a": 0.5, "b": 0.5}
        assert _weighted_subscore(pcts, weights) == pytest.approx(70.0)

    def test_renormalized_on_missing(self) -> None:
        """Missing metric's weight is redistributed to remaining metrics."""
        pcts = {"a": 80.0, "b": None, "c": 40.0}
        weights = {"a": 0.4, "b": 0.3, "c": 0.3}
        # Available: a (40%) and c (30%) → renorm to 4/7 and 3/7
        expected = (80.0 * 0.4 + 40.0 * 0.3) / (0.4 + 0.3)
        assert _weighted_subscore(pcts, weights) == pytest.approx(expected, rel=1e-6)

    def test_all_missing_returns_50(self) -> None:
        pcts = {"a": None, "b": None}
        weights = {"a": 0.5, "b": 0.5}
        assert _weighted_subscore(pcts, weights) == pytest.approx(50.0)


# ── score_bank_universe — core behaviour ──────────────────────────────────────

class TestScoreBankUniverse:
    def test_empty_input_returns_empty(self) -> None:
        assert score_bank_universe([]) == []

    def test_returns_list_of_bank_fundamental_scores(self) -> None:
        banks = [_make_bank(i) for i in range(1, 6)]
        results = score_bank_universe(banks)
        assert len(results) == 5
        assert all(isinstance(r, BankFundamentalScore) for r in results)

    def test_scores_in_range_0_to_100(self) -> None:
        banks = [_make_bank(i) for i in range(1, 11)]
        results = score_bank_universe(banks)
        for r in results:
            assert 0.0 <= r.fundamental_score <= 100.0
            assert 0.0 <= r.profitability_score <= 100.0
            assert 0.0 <= r.valuation_score <= 100.0
            assert 0.0 <= r.asset_quality_score <= 100.0
            assert 0.0 <= r.capital_score <= 100.0

    def test_sorted_by_score_descending(self) -> None:
        banks = [_make_bank(i) for i in range(1, 6)]
        results = score_bank_universe(banks)
        scores = [r.fundamental_score for r in results]
        assert scores == sorted(scores, reverse=True)

    def test_universe_size_set_correctly(self) -> None:
        banks = [_make_bank(i) for i in range(1, 8)]
        results = score_bank_universe(banks)
        assert all(r.universe_size == 7 for r in results)

    def test_universe_ranks_assigned(self) -> None:
        # Use distinct NIM values so all scores differ and ranks are unique
        banks = [_make_bank(i, nim=float(i)) for i in range(1, 6)]
        results = score_bank_universe(banks)
        ranks = [r.universe_rank for r in results]
        assert sorted(ranks) == list(range(1, 6))

    def test_company_id_and_symbol_preserved(self) -> None:
        banks = [_make_bank(1), _make_bank(2)]
        meta = {1: ("HBL", 1), 2: ("MCB", 1)}
        results = score_bank_universe(banks, company_metadata=meta)
        symbols = {r.symbol for r in results}
        assert symbols == {"HBL", "MCB"}

    def test_sector_rank_set_with_metadata(self) -> None:
        # Distinct NIM values ensure unique scores and unique sector ranks
        banks = [
            _make_bank(1, nim=3.0),
            _make_bank(2, nim=4.0),
            _make_bank(3, nim=5.0),
        ]
        meta = {1: ("HBL", 5), 2: ("MCB", 5), 3: ("UBL", 5)}
        results = score_bank_universe(banks, company_metadata=meta)
        sector_ranks = [r.sector_rank for r in results]
        assert all(sr is not None for sr in sector_ranks)
        assert sorted(sector_ranks) == [1, 2, 3]


# ── NPL ratio inversion (acceptance criterion 7) ──────────────────────────────

class TestNplRatioInversion:
    def test_lower_npl_gets_higher_asset_quality_score(self) -> None:
        """Acceptance criterion 7: NPL ratio inverted so lower NPL = higher AQ score."""
        good_bank = _make_bank(1, npl_ratio=2.0)   # low NPL → high quality
        bad_bank = _make_bank(2, npl_ratio=20.0)   # high NPL → low quality

        results = score_bank_universe([good_bank, bad_bank])
        by_id = {r.company_id: r for r in results}

        assert by_id[1].asset_quality_score > by_id[2].asset_quality_score

    def test_zero_npl_gives_maximum_aq_contribution(self) -> None:
        bank_zero = _make_bank(1, npl_ratio=0.0)
        bank_high = _make_bank(2, npl_ratio=30.0)

        results = score_bank_universe([bank_zero, bank_high])
        by_id = {r.company_id: r for r in results}
        assert by_id[1].asset_quality_score > by_id[2].asset_quality_score

    def test_cost_to_income_inverted(self) -> None:
        """Lower cost-to-income → higher profitability score."""
        efficient = _make_bank(1, cost_to_income=40.0)
        inefficient = _make_bank(2, cost_to_income=80.0)

        results = score_bank_universe([efficient, inefficient])
        by_id = {r.company_id: r for r in results}
        assert by_id[1].profitability_score > by_id[2].profitability_score


# ── Best / worst bank scoring ─────────────────────────────────────────────────

class TestBestWorstScoring:
    def _universe_of(self, n: int) -> list[Any]:
        """Create n banks with linearly increasing quality."""
        banks = []
        for i in range(1, n + 1):
            banks.append(
                _make_bank(
                    i,
                    nim=float(i),           # higher = better
                    npl_ratio=float(n - i + 1),  # lower number for higher i = better
                    car=float(i),
                    casa_ratio=float(i),
                    roe=float(i),
                )
            )
        return banks

    def test_best_bank_ranks_first(self) -> None:
        banks = self._universe_of(10)
        results = score_bank_universe(banks)
        # bank with company_id=10 has the best metrics
        assert results[0].company_id == 10

    def test_worst_bank_ranks_last(self) -> None:
        banks = self._universe_of(10)
        results = score_bank_universe(banks)
        assert results[-1].company_id == 1


# ── Missing metric handling ────────────────────────────────────────────────────

class TestMissingMetrics:
    def test_all_none_metrics_gets_50(self) -> None:
        """Company with all-None metrics defaults to 50 per sub-score."""
        all_none = _make_bank(
            1,
            nim=None,
            cost_to_income=None,
            npl_ratio=None,
            provision_coverage=None,
            car=None,
            casa_ratio=None,
            advances=None,
            deposits=None,
            roe=None,
            pb_ratio=None,
            pe_ratio=None,
            dividend_yield=None,
        )
        results = score_bank_universe([all_none])
        assert results[0].fundamental_score == pytest.approx(50.0)

    def test_partial_missing_no_penalty(self) -> None:
        """Companies with partially missing metrics should still score reasonably."""
        partial = _make_bank(1, provision_coverage=None, dividend_yield=None)
        full = _make_bank(2)

        results = score_bank_universe([partial, full])
        by_id = {r.company_id: r for r in results}
        # Both should be in a valid range
        assert 0.0 <= by_id[1].fundamental_score <= 100.0
        assert 0.0 <= by_id[2].fundamental_score <= 100.0

    def test_no_deposits_skips_advances_to_deposits(self) -> None:
        """advances_to_deposits computation doesn't crash when deposits=None."""
        bank_no_dep = _make_bank(1, deposits=None)
        bank_normal = _make_bank(2)
        results = score_bank_universe([bank_no_dep, bank_normal])
        assert len(results) == 2
        assert all(0.0 <= r.fundamental_score <= 100.0 for r in results)


# ── Uses latest fiscal_year per company ───────────────────────────────────────

class TestLatestFiscalYear:
    def test_uses_latest_row_when_multiple_years(self) -> None:
        old = _make_bank(1, fiscal_year=2021, nim=1.0, npl_ratio=15.0)
        new = _make_bank(1, fiscal_year=2023, nim=6.0, npl_ratio=3.0)
        competitor = _make_bank(2, fiscal_year=2023, nim=3.0, npl_ratio=7.0)

        results = score_bank_universe([old, new, competitor])
        by_id = {r.company_id: r for r in results}

        # company 1 should appear once (using 2023 data)
        assert len(results) == 2
        assert by_id[1].fiscal_year == 2023


# ── score_bank_single ─────────────────────────────────────────────────────────

class TestScoreBankSingle:
    def test_scores_relative_to_universe(self) -> None:
        universe = [_make_bank(i) for i in range(1, 6)]
        target = _make_bank(99, nim=10.0)  # best NIM in universe

        result = score_bank_single(target, universe)
        assert isinstance(result, BankFundamentalScore)
        assert result.company_id == 99

    def test_appends_target_when_not_in_universe(self) -> None:
        universe = [_make_bank(i) for i in range(1, 4)]
        target = _make_bank(99)

        result = score_bank_single(target, universe)
        assert result.universe_size == 4  # 3 + 1

    def test_does_not_duplicate_if_already_in_universe(self) -> None:
        universe = [_make_bank(i) for i in range(1, 4)]
        result = score_bank_single(universe[0], universe)
        assert result.universe_size == 3


# ── Advances/Deposits computed ratio ──────────────────────────────────────────

class TestAdvancesToDepositsRatio:
    def test_higher_ratio_gets_lower_capital_score(self) -> None:
        """Lower advances/deposits ratio = more liquidity = better capital score."""
        liquid = _make_bank(1, advances=500_000_000.0, deposits=1_000_000_000.0)   # 0.5
        illiquid = _make_bank(2, advances=950_000_000.0, deposits=1_000_000_000.0)  # 0.95

        results = score_bank_universe([liquid, illiquid])
        by_id = {r.company_id: r for r in results}
        assert by_id[1].capital_score > by_id[2].capital_score


# ── Data quality gate ─────────────────────────────────────────────────────────

class TestBankDataQuality:
    def test_complete_fresh_bank_has_high_dq(self) -> None:
        bank = _make_bank(1, fiscal_year=2024)
        score = _compute_data_quality_score(bank, current_year=2024)
        assert score >= 90.0

    def test_sparse_metrics_lower_completeness(self) -> None:
        sparse = _make_bank(
            1,
            fiscal_year=2024,
            nim=None,
            npl_ratio=None,
            car=None,
            casa_ratio=None,
            pb_ratio=None,
            roe=None,
        )
        score = _compute_data_quality_score(sparse, current_year=2024)
        # Completeness 0 + plausibility 30 + recency 20 = 50
        assert score == pytest.approx(50.0)
        assert score < settings.SCORE_DATA_QUALITY_MIN

    def test_stale_fiscal_year_reduces_recency(self) -> None:
        fresh = _compute_data_quality_score(_make_bank(1, fiscal_year=2024), current_year=2024)
        stale = _compute_data_quality_score(_make_bank(2, fiscal_year=2019), current_year=2024)
        assert fresh > stale

    def test_score_universe_attaches_dq(self) -> None:
        results = score_bank_universe([_make_bank(1), _make_bank(2)])
        assert all(r.data_quality_score is not None for r in results)
        assert all(0.0 <= r.data_quality_score <= 100.0 for r in results)

    def test_sparse_bank_triggers_insufficient_signal(self) -> None:
        sparse = _make_bank(
            1,
            fiscal_year=2019,
            nim=None,
            npl_ratio=None,
            car=None,
            casa_ratio=None,
            pb_ratio=None,
            roe=None,
        )
        scored = score_bank_universe([sparse, _make_bank(2)])
        sparse_score = next(r for r in scored if r.company_id == 1)
        assert sparse_score.data_quality_score < settings.SCORE_DATA_QUALITY_MIN

        result = aggregate_composite(
            sparse_score,
            None,
            None,
            is_bank=True,
        )
        assert result.signal == "INSUFFICIENT_RELIABLE_DATA"
