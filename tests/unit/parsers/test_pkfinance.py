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
    "total_liabilities",
    "long_term_debt",
    "short_term_debt",
    "cash_equivalents",
    "retained_earnings",
    "revenue",
    "gross_profit",
    "operating_profit",
    "net_profit",
    "interest_expense",
    "tax_expense",
    "eps",
    "dps",
    "book_value_per_share",
    "shares_outstanding",
    "pe_ratio",
    "pb_ratio",
    "ev_ebitda",
    "dividend_yield",
    "roe",
    "roce",
    "roa",
    "net_margin",
    "operating_margin",
    "gross_margin",
    "current_ratio",
    "debt_to_equity",
    "interest_coverage",
    "revenue_growth_yoy",
    "earnings_growth_yoy",
}

QUARTERLY_FIELDS = {
    "fiscal_year",
    "quarter",
    "revenue",
    "net_profit",
    "eps",
    "gross_margin",
    "operating_margin",
    "net_margin",
    "revenue_growth_qoq",
    "earnings_growth_qoq",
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


# ---------------------------------------------------------------------------
# AC6 — parse_annual(fixture_html, "ENGRO") → all 33 fields populated
# ---------------------------------------------------------------------------


def test_parse_annual_returns_all_33_fields(annual_html: str) -> None:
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
    assert fy2023["shares_outstanding"] == 1_000_000
    assert fy2023["total_assets"] == Decimal("500000.00")
    assert fy2023["revenue_growth_yoy"] == Decimal("25.00")


def test_parse_annual_fy2022_growth_is_none(annual_html: str) -> None:
    """FY2022 growth fields should be None (shown as '-' in fixture)."""
    records = parse_annual(annual_html, "ENGRO")
    fy2022 = next(r for r in records if r["fiscal_year"] == 2022)
    assert fy2022["revenue_growth_yoy"] is None
    assert fy2022["earnings_growth_yoy"] is None


def test_parse_annual_newest_year_first(annual_html: str) -> None:
    records = parse_annual(annual_html, "ENGRO")
    years = [r["fiscal_year"] for r in records]
    assert years == sorted(years, reverse=True), "Records must be newest first"


# ---------------------------------------------------------------------------
# AC7 — Missing fields in HTML → field is None, no exception
# ---------------------------------------------------------------------------


def test_parse_annual_missing_fields_are_none() -> None:
    """HTML with no tbody rows → all data fields None, no exception raised."""
    sparse_html = """
    <html><body>
    <table id="fundamentals-table">
      <thead><tr><th>Metric</th><th>FY2023</th></tr></thead>
      <tbody></tbody>
    </table>
    </body></html>
    """
    result = parse_annual(sparse_html, "ENGRO")
    assert len(result) == 1
    record = result[0]
    assert record["fiscal_year"] == 2023
    # All data fields should be None
    for field in ANNUAL_FIELDS - {"fiscal_year"}:
        assert record[field] is None, f"Expected None for field '{field}'"


def test_parse_annual_no_table_returns_empty_list() -> None:
    result = parse_annual("<html><body><p>no table here</p></body></html>", "ENGRO")
    assert result == []


def test_parse_annual_partial_fields_no_exception() -> None:
    """Only some rows present → present fields populated, missing ones None."""
    partial_html = """
    <html><body>
    <table id="fundamentals-table">
      <thead><tr><th>Metric</th><th>FY2023</th></tr></thead>
      <tbody>
        <tr><td>Revenue</td><td>100,000.00</td></tr>
        <tr><td>Net Profit</td><td>20,000.00</td></tr>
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
    # Should not raise; returns [] or partial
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
    assert isinstance(first["revenue"], Decimal)


def test_parse_quarterly_q4_2023_values(quarterly_html: str) -> None:
    records = parse_quarterly(quarterly_html, "ENGRO")
    q4 = next(r for r in records if r["quarter"] == 4 and r["fiscal_year"] == 2023)
    assert q4["revenue"] == Decimal("65000.00")
    assert q4["net_profit"] == Decimal("8000.00")
    assert q4["eps"] == Decimal("8.00")


def test_parse_quarterly_negative_growth(quarterly_html: str) -> None:
    """(4.69) in Q2 should be parsed as -4.69."""
    records = parse_quarterly(quarterly_html, "ENGRO")
    q2 = next(r for r in records if r["quarter"] == 2 and r["fiscal_year"] == 2023)
    assert q2["revenue_growth_qoq"] == Decimal("-4.69")


def test_parse_quarterly_missing_table_returns_empty() -> None:
    result = parse_quarterly("<html><body></body></html>", "ENGRO")
    assert result == []
