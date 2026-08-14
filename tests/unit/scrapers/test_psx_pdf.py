"""Unit tests for app/scrapers/psx_pdf.py — acceptance criterion 1."""

from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.scrapers.psx_pdf import (
    PdfListing,
    _infer_fiscal_year,
    _parse_announcements,
    _parse_company_page,
    discover_bank_pdfs,
)


# ── _infer_fiscal_year ────────────────────────────────────────────────────────

class TestInferFiscalYear:
    def test_extracts_year_from_title(self) -> None:
        result = _infer_fiscal_year("Annual Report 2023", date(2024, 3, 1))
        assert result == 2023

    def test_extracts_year_from_title_with_extra_text(self) -> None:
        result = _infer_fiscal_year("HBL Annual Report 2022 - Audited", date(2023, 5, 1))
        assert result == 2022

    def test_falls_back_to_prior_year_when_no_year_in_title(self) -> None:
        result = _infer_fiscal_year("Annual Report", date(2024, 3, 1))
        assert result == 2023  # announced_date.year - 1

    def test_uses_first_four_digit_year(self) -> None:
        # Title has both a date and a year; should pick the 20xx year
        result = _infer_fiscal_year("Annual Report for FY 2021-22", date(2022, 9, 1))
        assert result == 2021


# ── _parse_announcements ──────────────────────────────────────────────────────

_SAMPLE_PAYLOAD: list[dict] = [
    {
        "title": "HBL Annual Report 2023",
        "attachment": "https://dps.psx.com.pk/download/hbl_ar_2023.pdf",
        "date": "2024-03-15",
    },
    {
        "title": "HBL Quarterly Results Q1 2024",  # NOT an annual report
        "attachment": "https://dps.psx.com.pk/download/hbl_q1_2024.pdf",
        "date": "2024-04-20",
    },
    {
        "title": "HBL Annual Report 2022",
        "attachment": "https://dps.psx.com.pk/download/hbl_ar_2022.pdf",
        "date": "2023-02-28",
    },
    {
        "title": "Annual Accounts 2021",   # uses "Annual Accounts" alias
        "attachment": "https://dps.psx.com.pk/download/hbl_ar_2021.pdf",
        "date": "2022-01-10",
    },
    {
        "title": "Annual Report 2020",
        "attachment": None,              # no PDF URL → should be skipped
        "date": "2021-03-01",
    },
    {
        "title": "Annual Report 2019",
        "attachment": "https://dps.psx.com.pk/download/hbl_ar_2019.pdf",
        "date": "bad-date",             # unparseable date → should be skipped
    },
]


class TestParseAnnouncements:
    def test_filters_non_annual_reports(self) -> None:
        listings = _parse_announcements(_SAMPLE_PAYLOAD, "HBL")
        titles = {lst.fiscal_year for lst in listings}
        assert 2024 not in titles  # Q1 results should be excluded

    def test_returns_correct_listing_count(self) -> None:
        # 3 valid entries: 2023, 2022, 2021 (2020 has no PDF, 2019 has bad date)
        listings = _parse_announcements(_SAMPLE_PAYLOAD, "HBL")
        assert len(listings) == 3

    def test_listing_fields_populated(self) -> None:
        listings = _parse_announcements(_SAMPLE_PAYLOAD, "HBL")
        by_year = {lst.fiscal_year: lst for lst in listings}
        assert 2023 in by_year
        listing = by_year[2023]
        assert listing.symbol == "HBL"
        assert listing.pdf_url == "https://dps.psx.com.pk/download/hbl_ar_2023.pdf"
        assert listing.announced_date == date(2024, 3, 15)

    def test_annual_accounts_alias_matched(self) -> None:
        listings = _parse_announcements(_SAMPLE_PAYLOAD, "HBL")
        by_year = {lst.fiscal_year: lst for lst in listings}
        assert 2021 in by_year  # "Annual Accounts" alias

    def test_skips_entry_without_pdf_url(self) -> None:
        listings = _parse_announcements(_SAMPLE_PAYLOAD, "HBL")
        by_year = {lst.fiscal_year: lst for lst in listings}
        assert 2020 not in by_year

    def test_skips_entry_with_bad_date(self) -> None:
        listings = _parse_announcements(_SAMPLE_PAYLOAD, "HBL")
        by_year = {lst.fiscal_year: lst for lst in listings}
        assert 2019 not in by_year

    def test_symbol_embedded_in_listings(self) -> None:
        listings = _parse_announcements(_SAMPLE_PAYLOAD, "HBL")
        assert all(lst.symbol == "HBL" for lst in listings)


# ── _parse_company_page (HTML) ────────────────────────────────────────────────

_SAMPLE_HTML = """
<table>
  <tbody>
    <tr>
      <td>Mar 4, 2026</td>
      <td>Transmission of Annual Report for the Year Ended December 31, 2025</td>
      <td><a href="/download/document/271999.pdf">PDF</a></td>
    </tr>
    <tr>
      <td>Feb 25, 2026</td>
      <td>Financial Results for the Quarter Ended December 31, 2025</td>
      <td><a href="/download/document/271010.pdf">PDF</a></td>
    </tr>
    <tr>
      <td>Mar 10, 2024</td>
      <td>HBL Annual Report 2023</td>
      <td><a href="/download/document/hbl_2023.pdf">PDF</a></td>
    </tr>
  </tbody>
</table>
"""


class TestParseCompanyPage:
    def test_extracts_annual_reports_only(self) -> None:
        listings = _parse_company_page(_SAMPLE_HTML, "UBL")
        years = {lst.fiscal_year for lst in listings}
        assert 2025 in years
        assert 2023 in years
        assert len(listings) == 2

    def test_builds_absolute_pdf_urls(self) -> None:
        listings = _parse_company_page(_SAMPLE_HTML, "UBL")
        by_year = {lst.fiscal_year: lst for lst in listings}
        assert by_year[2025].pdf_url.endswith("/download/document/271999.pdf")


# ── discover_bank_pdfs (integration layer with mocked HTTP) ──────────────────

class TestDiscoverBankPdfs:
    @pytest.mark.asyncio
    async def test_returns_pdf_listings_from_mocked_response(self) -> None:
        mock_response = MagicMock()
        mock_response.text = _SAMPLE_HTML
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.get = AsyncMock(return_value=mock_response)

        listings = await discover_bank_pdfs("UBL", client=mock_client)

        assert isinstance(listings, list)
        assert len(listings) == 2
        assert all(isinstance(lst, PdfListing) for lst in listings)

    @pytest.mark.asyncio
    async def test_results_sorted_newest_first(self) -> None:
        mock_response = MagicMock()
        mock_response.text = _SAMPLE_HTML
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.get = AsyncMock(return_value=mock_response)

        listings = await discover_bank_pdfs("UBL", client=mock_client)
        assert listings[0].fiscal_year > listings[1].fiscal_year

    @pytest.mark.asyncio
    async def test_http_error_is_reraised(self) -> None:
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.get = AsyncMock(
            side_effect=httpx.RequestError("Connection refused", request=MagicMock())
        )

        with pytest.raises(httpx.RequestError):
            await discover_bank_pdfs("HBL", client=mock_client)

    @pytest.mark.asyncio
    async def test_empty_html_returns_empty_list(self) -> None:
        mock_response = MagicMock()
        mock_response.text = "<html><body></body></html>"
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.get = AsyncMock(return_value=mock_response)

        listings = await discover_bank_pdfs("HBL", client=mock_client)
        assert listings == []
