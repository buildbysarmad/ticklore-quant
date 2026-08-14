"""Unit tests for ingest_company_fundamentals (scraper and DB mocked)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.company import Company
from app.services.ingest import (
    FundamentalsIngestResult,
    _build_annual_row,
    _derive_debt_to_equity,
    _derive_interest_coverage,
    _derive_revenue_growth_yoy,
    _derive_roa,
    _derive_total_liabilities,
    ingest_company_fundamentals,
)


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


def _make_mock_db(
    company: Company | None,
    *,
    max_scraped_at: datetime | None = None,
) -> AsyncMock:
    """Build a mock AsyncSession for company lookup + freshness check."""
    company_result = MagicMock()
    company_result.scalar_one_or_none.return_value = company
    fresh_result = MagicMock()
    fresh_result.scalar_one_or_none.return_value = max_scraped_at
    upsert_result = MagicMock()

    db = AsyncMock()
    db.flush = AsyncMock()

    if company is None:
        db.execute = AsyncMock(return_value=company_result)
    else:
        calls: list[MagicMock] = [company_result, fresh_result]
        calls.extend([upsert_result] * 20)

        async def _execute(*_a: Any, **_k: Any) -> MagicMock:
            return calls.pop(0)

        db.execute = AsyncMock(side_effect=_execute)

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
    # SELECT company + SELECT max(scraped_at) + two INSERT/UPSERT calls
    assert mock_db.execute.await_count == 4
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

    # SELECT company + SELECT max(scraped_at) + 1 upsert
    assert mock_db.execute.await_count == 3
    mock_db.flush.assert_awaited_once()


@pytest.mark.asyncio
async def test_ingest_skips_when_fresh() -> None:
    """Within 90-day freshness window, do not call the scraper."""
    company = Company(id=1, symbol="ENGRO", name="Engro Corp", is_bank=False, is_active=True)
    recent = datetime.now(timezone.utc) - timedelta(days=10)
    mock_db = _make_mock_db(company, max_scraped_at=recent)
    mock_scraper = _make_mock_scraper([_make_annual_record(2023)])

    result = await ingest_company_fundamentals("ENGRO", mock_db, scraper=mock_scraper)

    assert result == FundamentalsIngestResult(status="skipped_fresh", upserted=0)
    mock_scraper.fetch_annual.assert_not_awaited()
    mock_db.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_ingest_no_data_distinct_from_skip() -> None:
    """Empty scraper result is no_data, not skipped_fresh."""
    company = Company(id=1, symbol="786R", name="786", is_bank=False, is_active=True)
    mock_db = _make_mock_db(company)
    mock_scraper = _make_mock_scraper([])

    result = await ingest_company_fundamentals("786R", mock_db, scraper=mock_scraper)

    assert result.status == "no_data"
    assert result.upserted == 0


@pytest.mark.asyncio
async def test_ingest_force_bypasses_freshness() -> None:
    company = Company(id=1, symbol="ENGRO", name="Engro Corp", is_bank=False, is_active=True)
    recent = datetime.now(timezone.utc) - timedelta(days=10)
    mock_db = _make_mock_db(company, max_scraped_at=recent)
    mock_scraper = _make_mock_scraper([_make_annual_record(2023)])

    result = await ingest_company_fundamentals(
        "ENGRO", mock_db, scraper=mock_scraper, force=True
    )

    assert result == FundamentalsIngestResult(status="upserted", upserted=1)
    mock_scraper.fetch_annual.assert_awaited_once_with("ENGRO")
    mock_db.flush.assert_awaited_once()


def test_derive_revenue_growth_yoy_from_revenue_series() -> None:
    records = [
        {"fiscal_year": 2024, "revenue": Decimal("125"), "revenue_growth_yoy": None},
        {"fiscal_year": 2023, "revenue": Decimal("100"), "revenue_growth_yoy": None},
        {"fiscal_year": 2022, "revenue": Decimal("80"), "revenue_growth_yoy": None},
    ]
    _derive_revenue_growth_yoy(records)
    by_year = {r["fiscal_year"]: r for r in records}
    assert by_year[2024]["revenue_growth_yoy"] == Decimal("25")
    assert by_year[2023]["revenue_growth_yoy"] == Decimal("25")
    assert by_year[2022]["revenue_growth_yoy"] is None


# ---------------------------------------------------------------------------
# Derivations of fields pkfinance does not publish directly
# ---------------------------------------------------------------------------


class TestDeriveTotalLiabilities:
    def test_assets_minus_equity(self) -> None:
        assert _derive_total_liabilities(Decimal("500"), Decimal("150")) == Decimal("350")

    def test_none_when_missing_input(self) -> None:
        assert _derive_total_liabilities(None, Decimal("150")) is None
        assert _derive_total_liabilities(Decimal("500"), None) is None

    def test_none_when_negative(self) -> None:
        # pkfinance's "Fixed Assets" understates true assets, so equity can
        # exceed it — do not fabricate negative liabilities.
        assert _derive_total_liabilities(Decimal("100"), Decimal("150")) is None


class TestDeriveDebtToEquity:
    def test_ratio(self) -> None:
        assert _derive_debt_to_equity(Decimal("100"), Decimal("200")) == Decimal("0.5")

    def test_none_when_missing_input(self) -> None:
        assert _derive_debt_to_equity(None, Decimal("200")) is None
        assert _derive_debt_to_equity(Decimal("100"), None) is None

    def test_none_for_nonpositive_equity(self) -> None:
        assert _derive_debt_to_equity(Decimal("100"), Decimal("0")) is None
        assert _derive_debt_to_equity(Decimal("100"), Decimal("-50")) is None


class TestDeriveRoa:
    def test_percentage(self) -> None:
        assert _derive_roa(Decimal("30"), Decimal("500")) == Decimal("6")

    def test_negative_profit_allowed(self) -> None:
        assert _derive_roa(Decimal("-25"), Decimal("500")) == Decimal("-5")

    def test_none_when_missing_or_nonpositive_assets(self) -> None:
        assert _derive_roa(None, Decimal("500")) is None
        assert _derive_roa(Decimal("30"), None) is None
        assert _derive_roa(Decimal("30"), Decimal("0")) is None


class TestDeriveInterestCoverage:
    def test_grosses_up_tax(self) -> None:
        # net 70, tax 30% → pre-tax 100; +interest 20 → EBIT 120; /20 = 6x
        result = _derive_interest_coverage(Decimal("70"), Decimal("20"), Decimal("30"))
        assert result == Decimal("6")

    def test_no_tax_pct_uses_net_profit(self) -> None:
        # (30 + 15) / 15 = 3x
        result = _derive_interest_coverage(Decimal("30"), Decimal("15"), None)
        assert result == Decimal("3")

    def test_loss_year_not_grossed_up(self) -> None:
        # losses: (-30 + 15) / 15 = -1x
        result = _derive_interest_coverage(Decimal("-30"), Decimal("15"), Decimal("29"))
        assert result == Decimal("-1")

    def test_none_when_no_interest_expense(self) -> None:
        assert _derive_interest_coverage(Decimal("30"), None, None) is None
        assert _derive_interest_coverage(Decimal("30"), Decimal("0"), None) is None

    def test_capped(self) -> None:
        result = _derive_interest_coverage(Decimal("99999999"), Decimal("0.01"), None)
        assert result == Decimal("9999")


class TestBuildAnnualRowDerivations:
    def test_derived_fields_populated(self) -> None:
        record = {
            "fiscal_year": 2024,
            "total_assets": Decimal("500"),
            "total_equity": Decimal("150"),
            "long_term_debt": Decimal("75"),
            "net_profit": Decimal("30"),
            "interest_expense": Decimal("15"),
            "income_tax_pct": Decimal("25"),
        }
        row = _build_annual_row(record, company_id=1, scraped_at=datetime.now(timezone.utc))
        assert row["total_liabilities"] == Decimal("350")
        assert row["debt_to_equity"] == Decimal("0.5")
        assert row["roa"] == Decimal("6")
        # pre-tax 40; (40 + 15) / 15 ≈ 3.6667
        assert row["interest_coverage"] == Decimal("3.6667")

    def test_unavailable_fields_stay_none(self) -> None:
        record = {"fiscal_year": 2024, "net_profit": Decimal("30")}
        row = _build_annual_row(record, company_id=1, scraped_at=datetime.now(timezone.utc))
        for field in ("ev_ebitda", "current_ratio", "roce", "gross_profit", "total_liabilities", "debt_to_equity", "roa", "interest_coverage"):
            assert row[field] is None, field
