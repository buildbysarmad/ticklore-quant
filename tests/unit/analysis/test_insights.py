"""Tests for app.analysis.insights — pure computation functions."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.analysis.insights import (
    LAYMAN_TRANSLATIONS,
    compute_asset_allocation,
    compute_cagr,
    compute_cagr_table,
    compute_eps_growth_projection,
    compute_gordon_growth,
    compute_pareto_returns,
    compute_pareto_volume,
    compute_pb_fair_value,
    compute_pe_fair_value,
    compute_rule_of_72,
    compute_valuation_consensus,
)


# ── CAGR ─────────────────────────────────────────────────────────────────────


class TestComputeCagr:
    def test_basic_growth(self):
        # 100 -> 200 in 3 years ≈ 26%
        result = compute_cagr(100, 200, 3)
        assert result is not None
        assert round(result * 100, 1) == 26.0

    def test_one_year_double(self):
        result = compute_cagr(100, 200, 1)
        assert result is not None
        assert round(result, 2) == 1.0  # 100% growth

    def test_no_growth(self):
        result = compute_cagr(100, 100, 5)
        assert result is not None
        assert result == 0.0

    def test_negative_start_returns_none(self):
        assert compute_cagr(-100, 200, 3) is None

    def test_zero_start_returns_none(self):
        assert compute_cagr(0, 200, 3) is None

    def test_zero_years_returns_none(self):
        assert compute_cagr(100, 200, 0) is None

    def test_decimal_inputs(self):
        result = compute_cagr(Decimal("50"), Decimal("100"), 2)
        assert result is not None
        assert round(result * 100, 1) == 41.4  # ~41.4%


# ── Rule of 72 ───────────────────────────────────────────────────────────────


class TestRuleOf72:
    def test_basic(self):
        # At 10% growth, ~7.2 years to double
        result = compute_rule_of_72(10.0)
        assert result == 7.2

    def test_high_growth(self):
        result = compute_rule_of_72(24.0)
        assert result == 3.0

    def test_zero_returns_none(self):
        assert compute_rule_of_72(0) is None

    def test_negative_returns_none(self):
        assert compute_rule_of_72(-5.0) is None


# ── CAGR Table ───────────────────────────────────────────────────────────────


class TestComputeCagrTable:
    def test_with_3_years_data(self):
        fundamentals = [
            {"fiscal_year": 2022, "revenue": 1000, "net_profit": 100, "eps": 10},
            {"fiscal_year": 2023, "revenue": 1200, "net_profit": 120, "eps": 12},
            {"fiscal_year": 2024, "revenue": 1440, "net_profit": 144, "eps": 14.4},
        ]
        prices = {"current_close": 200.0, "close_1y": 150.0, "close_3y": None, "close_5y": None}
        result = compute_cagr_table(fundamentals, prices)

        assert len(result["metrics"]) == 4
        assert result["metrics"][0]["label"] == "Revenue"
        assert result["metrics"][3]["label"] == "Stock Price"
        # 1yr price CAGR: (200/150)^1 - 1 = 33.3%
        assert result["metrics"][3]["cagr_1y"] is not None
        assert round(result["metrics"][3]["cagr_1y"] * 100, 1) == 33.3

    def test_empty_fundamentals(self):
        result = compute_cagr_table([], {"current_close": 100.0})
        assert len(result["metrics"]) == 4
        for m in result["metrics"][:3]:
            assert m["cagr_1y"] is None

    def test_rule_of_72_in_result(self):
        prices = {"current_close": 200.0, "close_1y": 100.0}
        result = compute_cagr_table([], prices)
        # 100% growth → rule of 72 = 0.72 years
        assert result["rule_of_72_1y"] is not None
        assert result["rule_of_72_1y"] == 0.72


# ── Pareto ───────────────────────────────────────────────────────────────────


class TestParetoReturns:
    def test_basic_pareto(self):
        companies = [
            {"symbol": "A", "name": "Company A", "return_pct": 50},
            {"symbol": "B", "name": "Company B", "return_pct": 30},
            {"symbol": "C", "name": "Company C", "return_pct": 10},
            {"symbol": "D", "name": "Company D", "return_pct": 5},
            {"symbol": "E", "name": "Company E", "return_pct": 5},
        ]
        result = compute_pareto_returns(companies)
        assert result["analysis_type"] == "returns"
        assert result["items"][0]["symbol"] == "A"  # highest return first
        assert result["items"][0]["cumulative_pct"] == 50.0
        assert result["top_20_count"] == 1  # 20% of 5

    def test_negative_returns_excluded(self):
        companies = [
            {"symbol": "A", "name": "A", "return_pct": 50},
            {"symbol": "B", "name": "B", "return_pct": -10},
        ]
        result = compute_pareto_returns(companies)
        assert len(result["items"]) == 1

    def test_empty_list(self):
        result = compute_pareto_returns([])
        assert result["items"] == []


class TestParetoVolume:
    def test_basic_volume(self):
        companies = [
            {"symbol": "A", "name": "A", "total_volume": 1_000_000},
            {"symbol": "B", "name": "B", "total_volume": 500_000},
            {"symbol": "C", "name": "C", "total_volume": 100_000},
        ]
        result = compute_pareto_volume(companies)
        assert result["analysis_type"] == "volume"
        assert result["items"][0]["symbol"] == "A"
        # Cumulative: A=62.5%, B=93.75%, C=100%
        assert result["items"][0]["cumulative_pct"] == pytest.approx(62.5, abs=0.1)


# ── Asset Allocation ─────────────────────────────────────────────────────────


class TestAssetAllocation:
    def test_young_investor(self):
        result = compute_asset_allocation(25)
        assert result["equity_pct"] == 85.0
        assert result["fixed_income_pct"] == 15.0
        assert result["equity_label"] == "KSE-100 Stocks"

    def test_middle_aged(self):
        result = compute_asset_allocation(45)
        assert result["equity_pct"] == 65.0
        assert result["fixed_income_pct"] == 35.0

    def test_retiree(self):
        result = compute_asset_allocation(70)
        assert result["equity_pct"] == 40.0
        assert result["fixed_income_pct"] == 60.0

    def test_over_110_clamps_to_zero(self):
        result = compute_asset_allocation(120)
        assert result["equity_pct"] == 0.0
        assert result["fixed_income_pct"] == 100.0

    def test_with_high_sbp_rate(self):
        result = compute_asset_allocation(30, sbp_rate=17.0)
        assert "17.0%" in result["sbp_explanation"]
        assert "attractive" in result["sbp_explanation"]

    def test_with_low_sbp_rate(self):
        result = compute_asset_allocation(30, sbp_rate=7.0)
        assert "better long-term returns" in result["sbp_explanation"]

    def test_with_moderate_sbp_rate(self):
        result = compute_asset_allocation(30, sbp_rate=12.0)
        assert "balanced" in result["sbp_explanation"]


# ── Valuation Models ─────────────────────────────────────────────────────────


class TestPeFairValue:
    def test_basic(self):
        result = compute_pe_fair_value(20.0, 15.0)
        assert result == 300.0

    def test_negative_eps_returns_none(self):
        assert compute_pe_fair_value(-5, 15) is None

    def test_decimal_inputs(self):
        result = compute_pe_fair_value(Decimal("25.50"), Decimal("12.0"))
        assert result == 306.0


class TestPbFairValue:
    def test_basic(self):
        result = compute_pb_fair_value(100.0, 2.5)
        assert result == 250.0

    def test_zero_bvps_returns_none(self):
        assert compute_pb_fair_value(0, 2.5) is None


class TestGordonGrowth:
    def test_basic(self):
        # DPS=10, g=5%, r=SBP(13%)+premium(5%)=18%
        # P = 10 * 1.05 / (0.18 - 0.05) = 10.5 / 0.13 ≈ 80.77
        result = compute_gordon_growth(10.0, 0.05, 13.0)
        assert result is not None
        assert round(result, 2) == 80.77

    def test_r_equals_g_returns_none(self):
        # g=18% = r → division by zero
        assert compute_gordon_growth(10.0, 0.18, 13.0) is None

    def test_negative_growth_returns_none(self):
        assert compute_gordon_growth(10.0, -0.05, 13.0) is None

    def test_zero_dps_returns_none(self):
        assert compute_gordon_growth(0, 0.05, 13.0) is None


class TestEpsGrowthProjection:
    def test_basic(self):
        # EPS=20, 10% CAGR, ~0.5 years remaining, avg PE=15
        target = date.today() + timedelta(days=183)
        result = compute_eps_growth_projection(20.0, 0.10, target, 15.0)
        assert result is not None
        assert result > 300  # should be > 20 * 15

    def test_past_date_returns_none(self):
        past = date.today() - timedelta(days=30)
        assert compute_eps_growth_projection(20.0, 0.10, past, 15.0) is None

    def test_negative_eps_returns_none(self):
        target = date.today() + timedelta(days=180)
        assert compute_eps_growth_projection(-5, 0.10, target, 15.0) is None


# ── Valuation Consensus ──────────────────────────────────────────────────────


class TestValuationConsensus:
    def test_all_models_valid(self):
        result = compute_valuation_consensus(
            pe_fair=300.0, pb_fair=250.0, gordon_fair=280.0, eps_proj_fair=320.0,
            current_price=200.0,
        )
        assert result["consensus_low"] == 250.0
        assert result["consensus_high"] == 320.0
        assert result["consensus_mid"] == 287.5  # mean of 250,280,300,320
        assert len(result["models"]) == 4
        # Check upside for PE model: (300-200)/200 = 50%
        pe_model = result["models"][0]
        assert pe_model["upside_pct"] == 50.0

    def test_some_models_none(self):
        result = compute_valuation_consensus(
            pe_fair=300.0, pb_fair=None, gordon_fair=None, eps_proj_fair=None,
            current_price=200.0,
        )
        assert result["consensus_low"] == 300.0
        assert result["consensus_high"] == 300.0
        assert result["consensus_mid"] == 300.0

    def test_all_models_none(self):
        result = compute_valuation_consensus(
            pe_fair=None, pb_fair=None, gordon_fair=None, eps_proj_fair=None,
            current_price=200.0,
        )
        assert result["consensus_low"] is None
        assert result["consensus_mid"] is None
        assert result["consensus_high"] is None

    def test_downside_shown_as_negative(self):
        result = compute_valuation_consensus(
            pe_fair=150.0, pb_fair=None, gordon_fair=None, eps_proj_fair=None,
            current_price=200.0,
        )
        assert result["models"][0]["upside_pct"] == -25.0


# ── Layman Translations ─────────────────────────────────────────────────────


class TestLaymanTranslations:
    def test_has_key_metrics(self):
        required = ["pe_ratio", "pb_ratio", "roe", "cagr", "sbp_policy_rate", "rule_of_72"]
        for key in required:
            assert key in LAYMAN_TRANSLATIONS
            assert "name" in LAYMAN_TRANSLATIONS[key]
            assert "explanation" in LAYMAN_TRANSLATIONS[key]
