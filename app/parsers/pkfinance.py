"""HTML parsers for pkfinance.info fundamentals pages.

pkfinance.info serves a Zope-generated HTML page with a single <table id="info">.
Row labels are in <th> elements (not <td>), and data cells are <td>.
Annual pages have a "Year" header row; quarterly pages have separate "Year" and
"Period" rows (e.g. Year=2026, Period=Q3).
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

import structlog
from bs4 import BeautifulSoup, Tag

_log = structlog.get_logger(__name__)

# ---------------------------------------------------------------------------
# Annual fundamentals: pkfinance label → our field name
# Labels on pkfinance.info include units like "M" (millions) and "Rs" (rupees).
# ---------------------------------------------------------------------------

_ANNUAL_LABEL_MAP: dict[str, str] = {
    # Balance Sheet
    "Fixed Assets M": "total_assets",
    "Long Term Debt M": "long_term_debt",
    "Working Capital M": "working_capital",
    "Paid up Capital M": "paid_up_capital",
    "Retained Earnings M": "retained_earnings",
    "Net Worth M": "total_equity",
    # Income Statement
    "Net Sales M": "revenue",
    "Export Sales M": "export_sales",
    "Financial Expenses M": "interest_expense",
    "Depreciation M": "depreciation",
    "Income Tax %": "income_tax_pct",
    "Net Profit M": "net_profit",
    # Per Share — Balance Sheet
    "O/S M": "shares_outstanding",
    "Book Value": "book_value_per_share",
    # Per Share — Income Statement
    "Sales/Share": "sales_per_share",
    "EPS Rs": "eps",
    "Diluted EPS": "diluted_eps",
    "Dividend Rs": "dps",
    "Cash Flow": "cash_flow_per_share",
    # Price History
    "Share price (high) Rs": "price_high",
    "Share price (low) Rs": "price_low",
    "Share price (avg) Rs": "price_avg",
    # Valuation Ratios
    "Net Profit Margin %": "net_margin",
    "ROE %": "roe",
    "P/BV": "pb_ratio",
    "Price/Sales": "price_to_sales",
    "P/E": "pe_ratio",
    "Price/Cash Flow": "price_to_cash_flow",
    "Dividend Yield": "dividend_yield",
    "Dividend Payout %": "dividend_payout",
    "Earnings Yield %": "earnings_yield",
    # Growth
    "PEG ratio": "peg_ratio",
    "Earnings Growth %": "earnings_growth_yoy",
    "EPS Growth %": "eps_growth",
}

# Fields whose values should be cast to int (not Decimal)
_ANNUAL_INT_FIELDS: frozenset[str] = frozenset({"shares_outstanding"})

# ---------------------------------------------------------------------------
# Quarterly fundamentals: pkfinance label → our field name
# Same table structure, fewer rows.
# ---------------------------------------------------------------------------

_QUARTERLY_LABEL_MAP: dict[str, str] = {
    # Balance Sheet
    "Paid up Capital M": "paid_up_capital",
    "Retained Earnings M": "retained_earnings",
    "Net Worth M": "net_worth",
    # Income Statement
    "Net Profit M": "net_profit",
    # Per Share
    "O/S M": "shares_outstanding",
    "Book Value": "book_value_per_share",
    "EPS Rs": "eps",
    "Diluted EPS": "diluted_eps",
    "Dividend Rs": "dps",
    # Valuation Ratios
    "ROE %": "roe",
    "P/BV": "pb_ratio",
    "P/E": "pe_ratio",
    "Dividend Yield": "dividend_yield",
    "Dividend Payout %": "dividend_payout",
    "Earnings Yield %": "earnings_yield",
    # Growth
    "Earnings Growth %": "earnings_growth_qoq",
    "EPS Growth %": "eps_growth",
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_QUARTER_RE = re.compile(r"Q([1-4])", re.IGNORECASE)


def _parse_number(raw: str) -> Decimal | None:
    """Convert a cell string to Decimal, handling commas, dashes, and (negatives).

    Returns None for blank, dash, or unparseable values — never raises.
    """
    stripped = raw.strip().rstrip("%")
    if not stripped or stripped in {"-", "—", "N/A", "n/a"}:
        return None
    negative = stripped.startswith("(") and stripped.endswith(")")
    cleaned = stripped.strip("()").replace(",", "").replace(" ", "")
    try:
        result = Decimal(cleaned)
        return -result if negative else result
    except InvalidOperation:
        return None


def _get_table(soup: BeautifulSoup, log: Any) -> Tag | None:
    """Find the data table. pkfinance.info uses <table id='info'>."""
    table = soup.find("table", id="info")
    if table is None:
        log.warning("pkfinance.parser.table_not_found", table_id="info")
    return table  # type: ignore[return-value]


def _extract_years_from_table(table: Tag) -> list[int]:
    """Extract fiscal years from the 'Year' header row.

    The Year row uses all <th> elements (first is "Year", rest are year values).
    """
    for row in table.find_all("tr"):
        cells = row.find_all(["th", "td"])
        if cells and cells[0].get_text(strip=True) == "Year":
            years: list[int] = []
            for cell in cells[1:]:
                match = _YEAR_RE.search(cell.get_text(strip=True))
                if match:
                    years.append(int(match.group(1)))
            return years
    return []


def _extract_quarters_from_table(
    table: Tag,
) -> tuple[list[tuple[int, int]], list[int]]:
    """Extract (quarter, year) pairs from separate Year and Period header rows.

    Periods may include non-quarter values like "9M" or "12M" — these are
    skipped, and only Q1-Q4 columns are included.

    Returns (quarter_headers, column_indices) where column_indices maps each
    record to the 0-based column position in the data rows (skipping label cell).
    """
    year_cells: list[str] = []
    period_cells: list[str] = []

    for row in table.find_all("tr"):
        cells = row.find_all(["th", "td"])
        if not cells:
            continue
        label = cells[0].get_text(strip=True)
        if label == "Year":
            year_cells = [c.get_text(strip=True) for c in cells[1:]]
        elif label == "Period":
            period_cells = [c.get_text(strip=True) for c in cells[1:]]

    if not year_cells or not period_cells:
        return [], []

    headers: list[tuple[int, int]] = []
    col_indices: list[int] = []
    for i in range(min(len(year_cells), len(period_cells))):
        year_match = _YEAR_RE.search(year_cells[i])
        quarter_match = _QUARTER_RE.search(period_cells[i])
        if year_match and quarter_match:
            headers.append((int(quarter_match.group(1)), int(year_match.group(1))))
            col_indices.append(i)
    return headers, col_indices


def _parse_data_rows(
    table: Tag,
    label_map: dict[str, str],
    records: list[dict[str, Any]],
    int_fields: frozenset[str] = frozenset(),
    col_indices: list[int] | None = None,
) -> None:
    """Walk all <tr> rows, match <th> labels against label_map, fill records.

    col_indices: if provided, maps each record to a specific 0-based column
    in the <td> list (used when some columns are skipped, e.g. "9M" periods).
    If None, records map 1:1 to consecutive <td> columns.
    """
    for row in table.find_all("tr"):
        th = row.find("th")
        if th is None:
            continue
        label = th.get_text(strip=True)
        field = label_map.get(label)
        if field is None:
            continue

        tds = row.find_all("td")
        for i, record in enumerate(records):
            col = col_indices[i] if col_indices else i
            raw = tds[col].get_text(strip=True) if col < len(tds) else ""
            num = _parse_number(raw)
            if field in int_fields:
                record[field] = int(num) if num is not None else None
            else:
                record[field] = num


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def parse_annual(html: str, symbol: str) -> list[dict[str, Any]]:
    """Parse a pkfinance.info annual fundamentals page.

    Returns a list of dicts (one per fiscal year found), newest first.
    Each dict always contains all expected fields; missing values are None.
    Never raises — parsing errors are logged and an empty list is returned.
    """
    log = _log.bind(symbol=symbol, parser="annual")
    try:
        soup = BeautifulSoup(html, "html.parser")
        table = _get_table(soup, log)
        if table is None:
            return []

        years = _extract_years_from_table(table)
        if not years:
            log.warning("pkfinance.parse_annual.no_years_in_header")
            return []

        all_fields = set(_ANNUAL_LABEL_MAP.values())
        records: list[dict[str, Any]] = [
            {"fiscal_year": y, **{f: None for f in all_fields}} for y in years
        ]

        _parse_data_rows(table, _ANNUAL_LABEL_MAP, records, _ANNUAL_INT_FIELDS)

        log.info("pkfinance.parse_annual.success", years=years, records=len(records))
        return records

    except Exception as exc:
        log.error("pkfinance.parse_annual.error", error=str(exc))
        return []


def parse_quarterly(html: str, symbol: str) -> list[dict[str, Any]]:
    """Parse a pkfinance.info quarterly fundamentals page.

    Returns a list of dicts (one per quarter found), newest first.
    Each dict contains fiscal_year, quarter, and all quarterly fields.
    Missing values are None. Never raises.
    """
    log = _log.bind(symbol=symbol, parser="quarterly")
    try:
        soup = BeautifulSoup(html, "html.parser")
        table = _get_table(soup, log)
        if table is None:
            return []

        quarter_headers, col_indices = _extract_quarters_from_table(table)
        if not quarter_headers:
            log.warning("pkfinance.parse_quarterly.no_quarters_in_header")
            return []

        all_fields = set(_QUARTERLY_LABEL_MAP.values())
        records: list[dict[str, Any]] = [
            {"fiscal_year": yr, "quarter": q, **{f: None for f in all_fields}}
            for q, yr in quarter_headers
        ]

        _parse_data_rows(table, _QUARTERLY_LABEL_MAP, records, col_indices=col_indices)

        log.info("pkfinance.parse_quarterly.success", quarters=len(records))
        return records

    except Exception as exc:
        log.error("pkfinance.parse_quarterly.error", error=str(exc))
        return []
