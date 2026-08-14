"""Unit tests for app/parsers/pdf_pdfplumber.py — acceptance criteria 2 & 3."""

from __future__ import annotations

import io
import os
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.parsers.pdf_pdfplumber import (
    BankMetricExtract,
    _clean_number,
    _extract_from_table,
    _extract_from_text,
    _match_metric,
    extract_bank_metrics_pdf,
)


# ── _clean_number ─────────────────────────────────────────────────────────────

class TestCleanNumber:
    def test_plain_number(self) -> None:
        assert _clean_number("12.5") == Decimal("12.5")

    def test_percentage_stripped(self) -> None:
        assert _clean_number("12.5%") == Decimal("12.5")

    def test_comma_thousands_stripped(self) -> None:
        assert _clean_number("1,234,567") == Decimal("1234567")

    def test_dash_returns_none(self) -> None:
        assert _clean_number("-") is None

    def test_em_dash_returns_none(self) -> None:
        assert _clean_number("—") is None

    def test_nil_returns_none(self) -> None:
        assert _clean_number("nil") is None

    def test_empty_string_returns_none(self) -> None:
        assert _clean_number("  ") is None

    def test_negative_number(self) -> None:
        assert _clean_number("(5.2)") is None or _clean_number("-5.2") == Decimal("-5.2")

    def test_large_nii_value(self) -> None:
        result = _clean_number("45,123,456,789")
        assert result == Decimal("45123456789")


# ── _match_metric ─────────────────────────────────────────────────────────────

class TestMatchMetric:
    def test_nim_full(self) -> None:
        assert _match_metric("Net Interest Margin") == "nim"

    def test_nim_abbreviated(self) -> None:
        assert _match_metric("NIM") == "nim"

    def test_npl_ratio(self) -> None:
        assert _match_metric("NPL Ratio") == "npl_ratio"

    def test_npl_full(self) -> None:
        assert _match_metric("Non-Performing Loans Ratio") == "npl_ratio"

    def test_npls_to_gross_advances(self) -> None:
        assert _match_metric("NPLs to Gross Advances") == "npl_ratio"

    def test_casa_to_total_deposits(self) -> None:
        assert _match_metric("CASA to total deposits") == "casa_ratio"

    def test_total_capital_to_rwa(self) -> None:
        assert _match_metric("Total capital to RWA") == "car"

    def test_car(self) -> None:
        assert _match_metric("Capital Adequacy Ratio") == "car"

    def test_car_abbreviated(self) -> None:
        assert _match_metric("CAR") == "car"

    def test_casa_ratio(self) -> None:
        assert _match_metric("CASA Ratio") == "casa_ratio"

    def test_cost_to_income(self) -> None:
        assert _match_metric("Cost to Income Ratio") == "cost_to_income"

    def test_cost_to_income_hyphenated(self) -> None:
        assert _match_metric("Cost-to-Income Ratio") == "cost_to_income"

    def test_nii(self) -> None:
        assert _match_metric("Net Interest Income") == "nii"

    def test_advances(self) -> None:
        assert _match_metric("Total Advances") == "advances"

    def test_deposits(self) -> None:
        assert _match_metric("Total Deposits") == "deposits"

    def test_unrecognized_returns_none(self) -> None:
        assert _match_metric("Other Income") is None

    def test_case_insensitive(self) -> None:
        assert _match_metric("NET INTEREST MARGIN") == "nim"


# ── _extract_from_table ───────────────────────────────────────────────────────

class TestExtractFromTable:
    def _make_table(self, rows: list[list[str | None]]) -> list[list[str | None]]:
        return rows

    def test_extracts_known_metrics(self) -> None:
        # Each row: [metric_name, prev_year_value, current_year_value]
        # Implementation takes the LAST numeric cell (rightmost = most recent)
        table = self._make_table([
            ["Net Interest Margin", "4.2%", "4.5%"],
            ["NPL Ratio", "8.0%", "7.1%"],
            ["Capital Adequacy Ratio", "14.8%", "15.2%"],
            ["CASA Ratio", "43.5%", "45.0%"],
            ["Cost to Income Ratio", "57.0%", "55.0%"],
        ])
        result = _extract_from_table(table, "HBL", 2023)
        assert result is not None
        assert result["nim"] == Decimal("4.5")
        assert result["npl_ratio"] == Decimal("7.1")
        assert result["car"] == Decimal("15.2")

    def test_uses_last_numeric_cell(self) -> None:
        """Last non-empty numeric cell is used (most recent year column)."""
        table = [
            ["NIM", "4.2", "4.5"],
            ["NPL Ratio", "8.0", "7.1"],
            ["CAR", "14.8", "15.2"],
        ]
        result = _extract_from_table(table, "HBL", 2023)
        assert result is not None
        assert result["nim"] == Decimal("4.5")
        assert result["npl_ratio"] == Decimal("7.1")

    def test_returns_none_for_sparse_table(self) -> None:
        """Returns None when fewer than 3 known metrics are found."""
        table = [
            ["NIM", "4.5"],
            ["Some Unknown", "100"],
        ]
        result = _extract_from_table(table, "HBL", 2023)
        assert result is None

    def test_none_cells_handled(self) -> None:
        table = [
            [None, "4.5"],
            ["NPL Ratio", None, "7.1"],
            ["CAR", "15.2"],
            ["CASA Ratio", "45.0"],
        ]
        result = _extract_from_table(table, "HBL", 2023)
        assert result is not None
        assert result.get("npl_ratio") == Decimal("7.1")


# ── _extract_from_text ────────────────────────────────────────────────────────

class TestExtractFromText:
    def test_growth_at_a_glance_layout(self) -> None:
        text = """
        GROWTH AT A GLANCE - 2020 TO 2025
        2020 2021 2022 2023 2024 2025
        NPLs to Gross Advances 6.3% 5.1% 4.8% 5.2% 4.3% 4.6%
        Total capital to RWA 17.2% 15.6% 14.8% 16.0% 17.7% 18.3%
        Cost : Income ratio 58.5% 57.1% 58.8% 56.8% 56.3% 55.6%
        Total Deposits 2,830,371 3,381,998 3,469,342 4,142,352 4,370,371 5,546,000
        """
        result = _extract_from_text([text], 2025)
        assert result["npl_ratio"] == Decimal("4.6")
        assert result["car"] == Decimal("18.3")
        assert result["cost_to_income"] == Decimal("55.6")
        assert result["deposits"] == Decimal("5546000")

    def test_descending_year_columns(self) -> None:
        text = """
        2025 2024 2023 2022 2021 2020
        CASA to total deposits 97.40% 97.24% 96.81% 95.93% 92.93% 92.96%
        NPLs to Gross advances ratio 6.76% 4.89% 8.66% 6.43% 7.94% 9.97%
        Capital Adequacy Ratio 19.53% 19.35% 20.39% 18.84% 17.01% 20.98%
        """
        result = _extract_from_text([text], 2025)
        assert result["casa_ratio"] == Decimal("97.40")
        assert result["npl_ratio"] == Decimal("6.76")
        assert result["car"] == Decimal("19.53")

    def test_numbered_performance_ratio_table(self) -> None:
        text = """
        Key 6 Years' Performance Ratios
        A Size Factors 2025 2024 2023 2022 2021 2020
        11 Infection Ratio - NPLs/ Gross Advances " 13.81 16.10 13.53 14.27 15.17 14.77
        20 Capital Adequacy Ratio % 26.21 27.80 25.47 21.59 20.39 19.78
        32 CASA " 80.73 79.49 78.92 79.43 83.47 84.12
        41 Cost to income ratio " 40.04 75.06 44.72 50.92 44.59 45.01
        """
        result = _extract_from_text([text], 2025)
        assert result["npl_ratio"] == Decimal("13.81")
        assert result["car"] == Decimal("26.21")
        assert result["casa_ratio"] == Decimal("80.73")
        assert result["cost_to_income"] == Decimal("40.04")

    def test_combined_row_with_embedded_casa(self) -> None:
        text = (
            "2025 2024 2023 2022 2021 2020\n"
            'Total Liabilities 815,689 708,690 629,948 CASA to total deposits " '
            "81.86% 81.94% 79.22% 79.19% 69.80% 68.65%"
        )
        result = _extract_from_text([text], 2025)
        assert result["casa_ratio"] == Decimal("81.86")

    def test_narrative_mentions(self) -> None:
        text = (
            "Our capital position remains strong with a Capital Adequacy Ratio of 19.53%, "
            "which is comfortably above regulatory thresholds.\n"
            "NPL ratio of 6.76%."
        )
        result = _extract_from_text([text], 2025)
        assert result["car"] == Decimal("19.53")
        assert result["npl_ratio"] == Decimal("6.76")


# ── extract_bank_metrics_pdf (acceptance criteria 2 & 3) ─────────────────────

class TestExtractBankMetricsPdf:
    def test_file_not_found_returns_none(self) -> None:
        """Non-existent path returns None instead of raising."""
        result = extract_bank_metrics_pdf("/nonexistent/path/to/file.pdf", "HBL", 2023)
        assert result is None

    def test_no_standard_table_returns_none(self) -> None:
        """Acceptance criterion 3: PDF without standard table returns None (OCR fallback triggered)."""
        # Patch pdfplumber.open to return a PDF with no matching tables
        mock_page = MagicMock()
        mock_page.extract_tables.return_value = [
            [["Unrelated Header", "Value"], ["Something else", "123"]]
        ]
        mock_page.extract_text.return_value = ""
        mock_pdf = MagicMock()
        mock_pdf.__enter__ = MagicMock(return_value=mock_pdf)
        mock_pdf.__exit__ = MagicMock(return_value=False)
        mock_pdf.pages = [mock_page]

        with patch("app.parsers.pdf_pdfplumber.pdfplumber.open", return_value=mock_pdf):
            result = extract_bank_metrics_pdf("fake.pdf", "HBL", 2023)

        assert result is None

    def test_returns_bank_metric_extract_when_table_found(self) -> None:
        """Acceptance criterion 2: standard table found → returns BankMetricExtract with metrics."""
        mock_page = MagicMock()
        mock_page.extract_text.return_value = ""
        mock_page.extract_tables.return_value = [
            [
                ["Net Interest Margin", "4.50%"],
                ["NPL Ratio", "7.10%"],
                ["Capital Adequacy Ratio", "15.20%"],
                ["CASA Ratio", "45.00%"],
                ["Cost to Income Ratio", "55.00%"],
                ["Net Interest Income", "45,123,456"],
                ["Total Advances", "1,234,567,890"],
                ["Total Deposits", "2,345,678,901"],
            ]
        ]
        mock_pdf = MagicMock()
        mock_pdf.__enter__ = MagicMock(return_value=mock_pdf)
        mock_pdf.__exit__ = MagicMock(return_value=False)
        mock_pdf.pages = [mock_page]

        with patch("app.parsers.pdf_pdfplumber.pdfplumber.open", return_value=mock_pdf):
            result = extract_bank_metrics_pdf("fake.pdf", "HBL", 2023)

        assert result is not None
        assert isinstance(result, BankMetricExtract)
        assert result.symbol == "HBL"
        assert result.fiscal_year == 2023
        assert result.nim == Decimal("4.50")
        assert result.npl_ratio == Decimal("7.10")
        assert result.car == Decimal("15.20")
        assert result.casa_ratio == Decimal("45.00")
        assert result.cost_to_income == Decimal("55.00")
        assert result.nii == Decimal("45123456")
        assert result.advances == Decimal("1234567890")
        assert result.deposits == Decimal("2345678901")

    def test_source_is_pdf_pdfplumber(self) -> None:
        mock_page = MagicMock()
        mock_page.extract_text.return_value = ""
        mock_page.extract_tables.return_value = [
            [
                ["NIM", "4.5"],
                ["NPL Ratio", "7.1"],
                ["CAR", "15.2"],
            ]
        ]
        mock_pdf = MagicMock()
        mock_pdf.__enter__ = MagicMock(return_value=mock_pdf)
        mock_pdf.__exit__ = MagicMock(return_value=False)
        mock_pdf.pages = [mock_page]

        with patch("app.parsers.pdf_pdfplumber.pdfplumber.open", return_value=mock_pdf):
            result = extract_bank_metrics_pdf("fake.pdf", "HBL", 2023)

        assert result is not None
        assert result.source == "pdf_pdfplumber"

    def test_text_fallback_when_tables_empty(self) -> None:
        mock_page = MagicMock()
        mock_page.extract_tables.return_value = []
        mock_page.extract_text.return_value = (
            "2020 2021 2022 2023 2024 2025\n"
            "NPLs to Gross Advances 6.3% 5.1% 4.8% 5.2% 4.3% 4.6%\n"
            "Total capital to RWA 17.2% 15.6% 14.8% 16.0% 17.7% 18.3%\n"
            "Cost : Income ratio 58.5% 57.1% 58.8% 56.8% 56.3% 55.6%\n"
        )
        mock_pdf = MagicMock()
        mock_pdf.__enter__ = MagicMock(return_value=mock_pdf)
        mock_pdf.__exit__ = MagicMock(return_value=False)
        mock_pdf.pages = [mock_page]

        with patch("app.parsers.pdf_pdfplumber.pdfplumber.open", return_value=mock_pdf):
            result = extract_bank_metrics_pdf("fake.pdf", "HBL", 2025)

        assert result is not None
        assert result.npl_ratio == Decimal("4.6")
        assert result.car == Decimal("18.3")

    def test_all_eight_metrics_extracted(self) -> None:
        """Acceptance criterion 2 — all 8 bank metrics returned from fixture."""
        mock_page = MagicMock()
        mock_page.extract_text.return_value = ""
        mock_page.extract_tables.return_value = [
            [
                ["Net Interest Margin", "3.8"],
                ["Net Interest Income", "50000000"],
                ["Cost-to-Income Ratio", "52.0"],
                ["NPL Ratio", "6.5"],
                ["Capital Adequacy Ratio", "16.1"],
                ["CASA Ratio", "44.2"],
                ["Total Advances", "900000000"],
                ["Total Deposits", "1800000000"],
            ]
        ]
        mock_pdf = MagicMock()
        mock_pdf.__enter__ = MagicMock(return_value=mock_pdf)
        mock_pdf.__exit__ = MagicMock(return_value=False)
        mock_pdf.pages = [mock_page]

        with patch("app.parsers.pdf_pdfplumber.pdfplumber.open", return_value=mock_pdf):
            result = extract_bank_metrics_pdf("fake.pdf", "MCB", 2023)

        assert result is not None
        assert result.nim is not None
        assert result.nii is not None
        assert result.cost_to_income is not None
        assert result.npl_ratio is not None
        assert result.car is not None
        assert result.casa_ratio is not None
        assert result.advances is not None
        assert result.deposits is not None

    def test_pdfplumber_exception_returns_none(self) -> None:
        with patch(
            "app.parsers.pdf_pdfplumber.pdfplumber.open",
            side_effect=Exception("Corrupted PDF"),
        ):
            result = extract_bank_metrics_pdf("corrupt.pdf", "HBL", 2023)
        assert result is None
