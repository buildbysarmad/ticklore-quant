"""HTML parsers for pkfinance.info fundamentals pages."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

import structlog
from bs4 import BeautifulSoup, Tag

_log = structlog.get_logger(__name__)

# ---------------------------------------------------------------------------
# Annual fundamentals label → AnnualFundamental field name
# ---------------------------------------------------------------------------

_ANNUAL_LABEL_MAP: dict[str, str] = {
    "Total Assets": "total_assets",
    "Total Equity": "total_equity",
    "Total Liabilities": "total_liabilities",
    "Long Term Debt": "long_term_debt",
    "Short Term Debt": "short_term_debt",
    "Cash & Equivalents": "cash_equivalents",
    "Retained Earnings": "retained_earnings",
    "Revenue": "revenue",
    "Gross Profit": "gross_profit",
    "Operating Profit / EBIT": "operating_profit",
    "Net Profit": "net_profit",
    "Interest Expense": "interest_expense",
    "Tax Expense": "tax_expense",
    "EPS": "eps",
    "DPS": "dps",
    "Book Value Per Share": "book_value_per_share",
    "Shares Outstanding": "shares_outstanding",
    "P/E Ratio": "pe_ratio",
    "P/B Ratio": "pb_ratio",
    "EV/EBITDA": "ev_ebitda",
    "Dividend Yield": "dividend_yield",
    "ROE": "roe",
    "ROCE": "roce",
    "ROA": "roa",
    "Net Margin": "net_margin",
    "Operating Margin": "operating_margin",
    "Gross Margin": "gross_margin",
    "Current Ratio": "current_ratio",
    "Debt to Equity": "debt_to_equity",
    "Interest Coverage": "interest_coverage",
    "Revenue Growth YoY": "revenue_growth_yoy",
    "Earnings Growth YoY": "earnings_growth_yoy",
}

# Fields whose values should be cast to int (not Decimal)
_ANNUAL_INT_FIELDS: frozenset[str] = frozenset({"shares_outstanding"})

# ---------------------------------------------------------------------------
# Quarterly fundamentals label → QuarterlyFundamental field name
# ---------------------------------------------------------------------------

_QUARTERLY_LABEL_MAP: dict[str, str] = {
    "Revenue": "revenue",
    "Net Profit": "net_profit",
    "EPS": "eps",
    "Gross Margin": "gross_margin",
    "Operating Margin": "operating_margin",
    "Net Margin": "net_margin",
    "Revenue Growth QoQ": "revenue_growth_qoq",
    "Earnings Growth QoQ": "earnings_growth_qoq",
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_QUARTER_RE = re.compile(r"\bQ([1-4])\s+((?:19|20)\d{2})(?!\d)", re.IGNORECASE)


def _parse_number(raw: str) -> Decimal | None:
    """Convert a cell string to Decimal, handling commas, dashes, and (negatives).

    Returns None for blank, dash, or unparseable values — never raises.
    """
    stripped = raw.strip()
    if not stripped or stripped in {"-", "—", "N/A", "n/a"}:
        return None
    negative = stripped.startswith("(") and stripped.endswith(")")
    cleaned = stripped.strip("()").replace(",", "").replace(" ", "")
    try:
        result = Decimal(cleaned)
        return -result if negative else result
    except InvalidOperation:
        return None


def _extract_year_headers(header_row: Tag) -> list[int]:
    """Return fiscal years from the first thead <tr>, skipping the label column."""
    years: list[int] = []
    for th in header_row.find_all(["th", "td"])[1:]:
        text = th.get_text(strip=True)
        match = _YEAR_RE.search(text)
        if match:
            years.append(int(match.group(1)))
    return years


def _extract_quarter_headers(header_row: Tag) -> list[tuple[int, int]]:
    """Return (quarter, year) tuples from the first thead <tr>, skipping label column."""
    quarters: list[tuple[int, int]] = []
    for th in header_row.find_all(["th", "td"])[1:]:
        text = th.get_text(strip=True)
        match = _QUARTER_RE.search(text)
        if match:
            quarters.append((int(match.group(1)), int(match.group(2))))
    return quarters


def _get_table(soup: BeautifulSoup, table_id: str, log: Any) -> Tag | None:
    table = soup.find("table", id=table_id)
    if table is None:
        log.warning("pkfinance.parser.table_not_found", table_id=table_id)
    return table  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def parse_annual(html: str, symbol: str) -> list[dict[str, Any]]:
    """Parse a pkfinance.info annual fundamentals page.

    Returns a list of dicts (one per fiscal year found), newest first.
    Each dict always contains all 33 expected fields; missing values are None.
    Never raises — parsing errors are logged and an empty list is returned.
    """
    log = _log.bind(symbol=symbol, parser="annual")
    try:
        soup = BeautifulSoup(html, "html.parser")
        table = _get_table(soup, "fundamentals-table", log)
        if table is None:
            return []

        thead = table.find("thead")
        if thead is None:
            log.warning("pkfinance.parse_annual.thead_not_found")
            return []

        header_rows = list(thead.find_all("tr"))
        if not header_rows:
            log.warning("pkfinance.parse_annual.no_header_rows")
            return []

        years = _extract_year_headers(header_rows[0])
        if not years:
            log.warning("pkfinance.parse_annual.no_years_in_header")
            return []

        # Pre-populate one record per year with all expected fields set to None
        all_fields = set(_ANNUAL_LABEL_MAP.values())
        records: list[dict[str, Any]] = [
            {"fiscal_year": y, **{f: None for f in all_fields}} for y in years
        ]

        tbody = table.find("tbody")
        if tbody is None:
            log.warning("pkfinance.parse_annual.tbody_not_found")
            return records

        for row in tbody.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) < 2:
                continue
            label = cells[0].get_text(strip=True)
            field = _ANNUAL_LABEL_MAP.get(label)
            if field is None:
                continue

            for i, record in enumerate(records):
                cell_idx = i + 1
                raw = cells[cell_idx].get_text(strip=True) if cell_idx < len(cells) else ""
                num = _parse_number(raw)
                if field in _ANNUAL_INT_FIELDS:
                    record[field] = int(num) if num is not None else None
                else:
                    record[field] = num

        log.info("pkfinance.parse_annual.success", years=years, records=len(records))
        return records

    except Exception as exc:
        log.error("pkfinance.parse_annual.error", error=str(exc))
        return []


def parse_quarterly(html: str, symbol: str) -> list[dict[str, Any]]:
    """Parse a pkfinance.info quarterly fundamentals page.

    Returns a list of dicts (one per quarter found), newest first.
    Each dict contains fiscal_year, quarter, and all QuarterlyFundamental fields.
    Missing values are None. Never raises.
    """
    log = _log.bind(symbol=symbol, parser="quarterly")
    try:
        soup = BeautifulSoup(html, "html.parser")
        table = _get_table(soup, "quarterly-table", log)
        if table is None:
            return []

        thead = table.find("thead")
        if thead is None:
            log.warning("pkfinance.parse_quarterly.thead_not_found")
            return []

        header_rows = list(thead.find_all("tr"))
        if not header_rows:
            log.warning("pkfinance.parse_quarterly.no_header_rows")
            return []

        quarter_headers = _extract_quarter_headers(header_rows[0])
        if not quarter_headers:
            log.warning("pkfinance.parse_quarterly.no_quarters_in_header")
            return []

        all_fields = set(_QUARTERLY_LABEL_MAP.values())
        records: list[dict[str, Any]] = [
            {"fiscal_year": yr, "quarter": q, **{f: None for f in all_fields}}
            for q, yr in quarter_headers
        ]

        tbody = table.find("tbody")
        if tbody is None:
            log.warning("pkfinance.parse_quarterly.tbody_not_found")
            return records

        for row in tbody.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) < 2:
                continue
            label = cells[0].get_text(strip=True)
            field = _QUARTERLY_LABEL_MAP.get(label)
            if field is None:
                continue

            for i, record in enumerate(records):
                cell_idx = i + 1
                raw = cells[cell_idx].get_text(strip=True) if cell_idx < len(cells) else ""
                record[field] = _parse_number(raw)

        log.info("pkfinance.parse_quarterly.success", quarters=len(records))
        return records

    except Exception as exc:
        log.error("pkfinance.parse_quarterly.error", error=str(exc))
        return []
