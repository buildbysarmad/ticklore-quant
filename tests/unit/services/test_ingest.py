"""Unit tests for ingest_company_fundamentals (scraper and DB mocked)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.company import Company
from app.services.ingest import ingest_company_fundamentals


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_annual_record(fiscal_year: int = 2023) -> dict[str, Any]:
    """Return a fully-populated parsed annual record."""
    return {
        "fiscal_year": fiscal_year,
        "total_assets": Decimal("500000.00"),
        "total_equity": Decimal("150000.00"),
        "total_liabilities": Decimal("350000.00"),
        "long_term_debt": Decimal("100000.00"),
        "short_term_debt": Decimal("50000.00"),
        "cash_equivalents": Decimal("30000.00"),
        "retained_earnings": Decimal("80000.00"),
        "revenue": Decimal("250000.00"),
        "gross_profit": Decimal("75000.00"),
        "operating_profit": Decimal("50000.00"),
        "net_profit": Decimal("30000.00"),
        "interest_expense": Decimal("15000.00"),
        "tax_expense": Decimal("10000.00"),
        "eps": Decimal("30.00"),
        "dps": Decimal("15.00"),
        "book_value_per_share": Decimal("150.00"),
        "shares_outstanding": 1_000_000,
        "pe_ratio": Decimal("12.50"),
        "pb_ratio": Decimal("2.50"),
        "ev_ebitda": Decimal("8.00"),
        "dividend_yield": Decimal("4.00"),
        "roe": Decimal("20.00"),
        "roce": Decimal("15.00"),
        "roa": Decimal("6.00"),
        "net_margin": Decimal("12.00"),
        "operating_margin": Decimal("20.00"),
        "gross_margin": Decimal("30.00"),
        "current_ratio": Decimal("1.50"),
        "debt_to_equity": Decimal("1.00"),
        "interest_coverage": Decimal("4.33"),
        "revenue_growth_yoy": Decimal("25.00"),
        "earnings_growth_yoy": Decimal("25.00"),
    }


def _make_mock_db(company: Company | None) -> AsyncMock:
    """Build a mock AsyncSession that returns *company* on scalar_one_or_none."""
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = company
    db = AsyncMock()
    db.execute = AsyncMock(return_value=mock_result)
    db.flush = AsyncMock()
    return db


def _make_mock_scraper(records: list[dict[str, Any]]) -> MagicMock:
    scraper = MagicMock()
    scraper.fetch_annual = AsyncMock(return_value=records)
    return scraper


# ---------------------------------------------------------------------------
# AC10 — ingest_company_fundamentals writes to DB
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ingest_writes_annual_records_to_db() -> None:
    """Happy path: company found, scraper returns 2 years, 2 upserts executed."""
    company = Company(id=1, symbol="ENGRO", name="Engro Corporation", is_bank=False, is_active=True)
    records = [_make_annual_record(2023), _make_annual_record(2022)]
    mock_db = _make_mock_db(company)
    mock_scraper = _make_mock_scraper(records)

    await ingest_company_fundamentals("ENGRO", mock_db, scraper=mock_scraper)

    mock_scraper.fetch_annual.assert_awaited_once_with("ENGRO")
    # One SELECT + two INSERT/UPSERT calls
    assert mock_db.execute.await_count == 3  # 1 SELECT + 2 upserts
    mock_db.flush.assert_awaited_once()


@pytest.mark.asyncio
async def test_ingest_raises_if_company_not_found() -> None:
    mock_db = _make_mock_db(company=None)
    mock_scraper = _make_mock_scraper([])

    with pytest.raises(ValueError, match="not found"):
        await ingest_company_fundamentals("UNKNOWN", mock_db, scraper=mock_scraper)

    mock_scraper.fetch_annual.assert_not_awaited()


@pytest.mark.asyncio
async def test_ingest_no_records_returns_early() -> None:
    """If the scraper returns an empty list, flush must not be called."""
    company = Company(id=1, symbol="ENGRO", name="Engro Corp", is_bank=False, is_active=True)
    mock_db = _make_mock_db(company)
    mock_scraper = _make_mock_scraper([])

    await ingest_company_fundamentals("ENGRO", mock_db, scraper=mock_scraper)

    mock_db.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_ingest_creates_scraper_if_none_provided() -> None:
    """When no scraper is passed, PkfinanceScraper() is instantiated internally."""
    company = Company(id=1, symbol="ENGRO", name="Engro Corp", is_bank=False, is_active=True)
    mock_db = _make_mock_db(company)

    mock_instance = MagicMock()
    mock_instance.fetch_annual = AsyncMock(return_value=[])

    with patch("app.services.ingest.PkfinanceScraper", return_value=mock_instance):
        await ingest_company_fundamentals("ENGRO", mock_db)

    mock_instance.fetch_annual.assert_awaited_once_with("ENGRO")


@pytest.mark.asyncio
async def test_ingest_single_year_one_upsert() -> None:
    company = Company(id=42, symbol="ENGRO", name="Engro Corp", is_bank=False, is_active=True)
    mock_db = _make_mock_db(company)
    mock_scraper = _make_mock_scraper([_make_annual_record(2023)])

    await ingest_company_fundamentals("ENGRO", mock_db, scraper=mock_scraper)

    # 1 SELECT + 1 upsert
    assert mock_db.execute.await_count == 2
    mock_db.flush.assert_awaited_once()
