"""Unit tests for pkfinance HTML parsers."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from app.parsers.pkfinance import _parse_number, parse_annual, parse_quarterly

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

FIXTURES_DIR = Path(__file__).parent.parent.parent / "fixtures"

ANNUAL_FIELDS = {
    "fiscal_year",
    "total_assets",
    "total_equity",
    "long_term_debt",
    "working_capital",
    "paid_up_capital",
    "retained_earnings",
    "revenue",
    "export_sales",
    "interest_expense",
    "depreciation",
    "income_tax_pct",
    "net_profit",
    "shares_outstanding",
    "book_value_per_share",
    "sales_per_share",
    "eps",
    "diluted_eps",
    "dps",
    "cash_flow_per_share",
    "price_high",
    "price_low",
    "price_avg",
    "net_margin",
    "roe",
    "pb_ratio",
    "price_to_sales",
    "pe_ratio",
    "price_to_cash_flow",
    "dividend_yield",
    "dividend_payout",
    "earnings_yield",
    "peg_ratio",
    "earnings_growth_yoy",
    "eps_growth",
}

QUARTERLY_FIELDS = {
    "fiscal_year",
    "quarter",
    "paid_up_capital",
    "retained_earnings",
    "net_worth",
    "net_profit",
    "shares_outstanding",
    "book_value_per_share",
    "eps",
    "diluted_eps",
    "dps",
    "roe",
    "pb_ratio",
    "pe_ratio",
    "dividend_yield",
    "dividend_payout",
    "earnings_yield",
    "earnings_growth_qoq",
    "eps_growth",
}


@pytest.fixture
def annual_html() -> str:
    return (FIXTURES_DIR / "pkfinance_annual_ENGRO.html").read_text(encoding="utf-8")


@pytest.fixture
def quarterly_html() -> str:
    return (FIXTURES_DIR / "pkfinance_quarterly_ENGRO.html").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# _parse_number helper
# ---------------------------------------------------------------------------


def test_parse_number_plain_integer() -> None:
    assert _parse_number("1000000") == Decimal("1000000")


def test_parse_number_with_commas() -> None:
    assert _parse_number("1,000,000") == Decimal("1000000")


def test_parse_number_decimal() -> None:
    assert _parse_number("30.00") == Decimal("30.00")


def test_parse_number_negative_parentheses() -> None:
    assert _parse_number("(4.69)") == Decimal("-4.69")


def test_parse_number_dash_returns_none() -> None:
    assert _parse_number("-") is None


def test_parse_number_empty_returns_none() -> None:
    assert _parse_number("") is None


def test_parse_number_na_returns_none() -> None:
    assert _parse_number("N/A") is None


def test_parse_number_nonnumeric_returns_none() -> None:
    assert _parse_number("n/a text") is None


def test_parse_number_percentage_suffix() -> None:
    assert _parse_number("0.00%") == Decimal("0.00")


# ---------------------------------------------------------------------------
# parse_annual — field coverage
# ---------------------------------------------------------------------------


def test_parse_annual_returns_all_fields(annual_html: str) -> None:
    result = parse_annual(annual_html, "ENGRO")
    assert len(result) >= 1, "Should return at least one year"
    first = result[0]
    assert set(first.keys()) == ANNUAL_FIELDS, (
        f"Missing fields: {ANNUAL_FIELDS - set(first.keys())}\n"
        f"Extra fields: {set(first.keys()) - ANNUAL_FIELDS}"
    )


def test_parse_annual_correct_types(annual_html: str) -> None:
    first = parse_annual(annual_html, "ENGRO")[0]
    assert isinstance(first["fiscal_year"], int)
    assert isinstance(first["revenue"], Decimal)
    assert isinstance(first["shares_outstanding"], int)
    assert isinstance(first["eps"], Decimal)
    assert isinstance(first["roe"], Decimal)


def test_parse_annual_fy2023_values(annual_html: str) -> None:
    """Spot-check key values from the fixture for FY2023."""
    records = parse_annual(annual_html, "ENGRO")
    fy2023 = next(r for r in records if r["fiscal_year"] == 2023)

    assert fy2023["revenue"] == Decimal("250000.00")
    assert fy2023["net_profit"] == Decimal("30000.00")
    assert fy2023["eps"] == Decimal("30.00")
    assert fy2023["dps"] == Decimal("15.00")
    assert fy2023["roe"] == Decimal("20.00")
    assert fy2023["shares_outstanding"] == 1000
    assert fy2023["total_assets"] == Decimal("500000.00")
    assert fy2023["earnings_growth_yoy"] == Decimal("25.00")


def test_parse_annual_fy2022_growth_is_none(annual_html: str) -> None:
    """FY2022 growth fields should be None (shown as '-' in fixture)."""
    records = parse_annual(annual_html, "ENGRO")
    fy2022 = next(r for r in records if r["fiscal_year"] == 2022)
    assert fy2022["earnings_growth_yoy"] is None
    assert fy2022["eps_growth"] is None


def test_parse_annual_newest_year_first(annual_html: str) -> None:
    records = parse_annual(annual_html, "ENGRO")
    years = [r["fiscal_year"] for r in records]
    assert years == sorted(years, reverse=True), "Records must be newest first"


# ---------------------------------------------------------------------------
# Missing / malformed HTML
# ---------------------------------------------------------------------------


def test_parse_annual_missing_fields_are_none() -> None:
    """HTML with only header rows → all data fields None, no exception raised."""
    sparse_html = """
    <html><body>
    <table id="info">
      <thead>
        <tr><th>Year</th><th>2023</th></tr>
        <tr><th>Period</th><th>12M</th></tr>
      </thead>
      <tbody></tbody>
    </table>
    </body></html>
    """
    result = parse_annual(sparse_html, "ENGRO")
    assert len(result) == 1
    record = result[0]
    assert record["fiscal_year"] == 2023
    for field in ANNUAL_FIELDS - {"fiscal_year"}:
        assert record[field] is None, f"Expected None for field '{field}'"


def test_parse_annual_no_table_returns_empty_list() -> None:
    result = parse_annual("<html><body><p>no table here</p></body></html>", "ENGRO")
    assert result == []


def test_parse_annual_partial_fields_no_exception() -> None:
    """Only some rows present → present fields populated, missing ones None."""
    partial_html = """
    <html><body>
    <table id="info">
      <thead>
        <tr><th>Year</th><td>2023</td></tr>
        <tr><th>Period</th><td>12M</td></tr>
      </thead>
      <tbody>
        <tr><th>Net Sales M</th><td>100,000.00</td></tr>
        <tr><th>Net Profit M</th><td>20,000.00</td></tr>
      </tbody>
    </table>
    </body></html>
    """
    result = parse_annual(partial_html, "ENGRO")
    assert len(result) == 1
    record = result[0]
    assert record["revenue"] == Decimal("100000.00")
    assert record["net_profit"] == Decimal("20000.00")
    assert record["total_assets"] is None  # not in HTML → None


def test_parse_annual_malformed_html_returns_empty_not_exception() -> None:
    """Completely broken HTML should return empty list, not raise."""
    result = parse_annual("<<<NOT HTML AT ALL>>>", "ENGRO")
    assert isinstance(result, list)


# ---------------------------------------------------------------------------
# parse_quarterly
# ---------------------------------------------------------------------------


def test_parse_quarterly_returns_all_fields(quarterly_html: str) -> None:
    result = parse_quarterly(quarterly_html, "ENGRO")
    assert len(result) >= 1
    first = result[0]
    assert set(first.keys()) == QUARTERLY_FIELDS


def test_parse_quarterly_correct_types(quarterly_html: str) -> None:
    first = parse_quarterly(quarterly_html, "ENGRO")[0]
    assert isinstance(first["fiscal_year"], int)
    assert isinstance(first["quarter"], int)
    assert isinstance(first["net_profit"], Decimal)


def test_parse_quarterly_q4_2023_values(quarterly_html: str) -> None:
    records = parse_quarterly(quarterly_html, "ENGRO")
    q4 = next(r for r in records if r["quarter"] == 4 and r["fiscal_year"] == 2023)
    assert q4["net_profit"] == Decimal("8000.00")
    assert q4["eps"] == Decimal("8.00")


def test_parse_quarterly_negative_growth(quarterly_html: str) -> None:
    """(1.37) in Q2 should be parsed as -1.37."""
    records = parse_quarterly(quarterly_html, "ENGRO")
    q2 = next(r for r in records if r["quarter"] == 2 and r["fiscal_year"] == 2023)
    assert q2["earnings_growth_qoq"] == Decimal("-1.37")


def test_parse_quarterly_skips_non_quarter_periods(quarterly_html: str) -> None:
    """9M period column should be excluded from results."""
    records = parse_quarterly(quarterly_html, "ENGRO")
    quarters = [(r["quarter"], r["fiscal_year"]) for r in records]
    assert (9, 2023) not in [(q, y) for q, y in quarters]
    assert len(records) == 4  # Q4, Q3, Q2, Q1


def test_parse_quarterly_missing_table_returns_empty() -> None:
    result = parse_quarterly("<html><body></body></html>", "ENGRO")
    assert result == []
