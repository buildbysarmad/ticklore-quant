"""Unit tests for ingest_prices (DB and psxdata fetcher mocked)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.models.company import Company
from app.scrapers.psx_prices import OHLCVRow
from app.services.ingest import ingest_prices


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_ohlcv(row_date: date = date(2024, 1, 15)) -> OHLCVRow:
    return OHLCVRow(
        symbol="ENGRO",
        date=row_date,
        open=Decimal("450.00"),
        high=Decimal("460.00"),
        low=Decimal("448.00"),
        close=Decimal("455.00"),
        volume=100_000,
    )


def _make_db(company: Company | None, latest_date: date | None) -> AsyncMock:
    """Mock AsyncSession returning *company* on first execute and *latest_date* on second."""
    company_result = MagicMock()
    company_result.scalar_one_or_none.return_value = company

    date_result = MagicMock()
    date_result.scalar_one_or_none.return_value = latest_date

    insert_result = MagicMock()
    insert_result.rowcount = 1  # 1 row inserted

    db = AsyncMock()
    # execute is called in order: SELECT company, SELECT max(date), INSERT
    db.execute = AsyncMock(side_effect=[company_result, date_result, insert_result])
    db.flush = AsyncMock()
    return db


def _make_fetcher(rows: list[OHLCVRow]) -> AsyncMock:
    fetcher = AsyncMock()
    fetcher.fetch_eod_history = AsyncMock(return_value=rows)
    return fetcher


# ---------------------------------------------------------------------------
# AC4 — ingest_prices writes rows to daily_prices
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ingest_prices_writes_rows_to_db() -> None:
    """AC4: ingest_prices with mocked fetcher results in DB execute calls."""
    company = Company(id=1, symbol="ENGRO", name="Engro Corp", is_bank=False, is_active=True)
    rows = [_make_ohlcv(date(2024, 1, 15)), _make_ohlcv(date(2024, 1, 16))]

    insert_result = MagicMock()
    insert_result.rowcount = 2

    company_result = MagicMock()
    company_result.scalar_one_or_none.return_value = company
    date_result = MagicMock()
    date_result.scalar_one_or_none.return_value = None  # no existing data
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[company_result, date_result, insert_result])
    db.flush = AsyncMock()

    fetcher = _make_fetcher(rows)

    stats = await ingest_prices("ENGRO", db, fetcher=fetcher, end_date=date(2024, 1, 16))

    assert stats["new_rows"] == 2
    assert stats["skipped_rows"] == 0
    # 3 execute calls: SELECT company + SELECT max(date) + INSERT
    assert db.execute.await_count == 3
    db.flush.assert_awaited_once()


# ---------------------------------------------------------------------------
# AC3 — Delta fetch: start_date computed from latest DB date
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ingest_prices_delta_fetch_start_date() -> None:
    """AC3: if DB has data to 2024-01-15, fetcher is called with start=2024-01-16."""
    company = Company(id=1, symbol="ENGRO", name="Engro Corp", is_bank=False, is_active=True)
    db = _make_db(company, date(2024, 1, 15))
    fetcher = _make_fetcher([_make_ohlcv(date(2024, 1, 16))])

    await ingest_prices("ENGRO", db, fetcher=fetcher, end_date=date(2024, 1, 31))

    fetcher.fetch_eod_history.assert_awaited_once_with(
        "ENGRO", date(2024, 1, 16), date(2024, 1, 31)
    )


@pytest.mark.asyncio
async def test_ingest_prices_no_existing_data_uses_5_year_backfill() -> None:
    """When no DB data exists, start_date is set to ~5 years before end_date."""
    company = Company(id=1, symbol="ENGRO", name="Engro Corp", is_bank=False, is_active=True)

    insert_result = MagicMock()
    insert_result.rowcount = 1
    company_result = MagicMock()
    company_result.scalar_one_or_none.return_value = company
    date_result = MagicMock()
    date_result.scalar_one_or_none.return_value = None  # no existing rows
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[company_result, date_result, insert_result])
    db.flush = AsyncMock()

    fetcher = _make_fetcher([_make_ohlcv()])
    end = date(2024, 6, 1)

    await ingest_prices("ENGRO", db, fetcher=fetcher, end_date=end)

    expected_start = end - timedelta(days=365 * 5)
    fetcher.fetch_eod_history.assert_awaited_once_with("ENGRO", expected_start, end)


# ---------------------------------------------------------------------------
# AC5 — Duplicate dates → ON CONFLICT DO NOTHING (no unique constraint error)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ingest_prices_already_up_to_date_returns_zero_rows() -> None:
    """AC5 (proxy): if latest_date >= end_date, no fetch is attempted and 0 rows returned."""
    company = Company(id=1, symbol="ENGRO", name="Engro Corp", is_bank=False, is_active=True)
    end = date(2024, 1, 15)

    company_result = MagicMock()
    company_result.scalar_one_or_none.return_value = company
    date_result = MagicMock()
    date_result.scalar_one_or_none.return_value = end  # DB already has today

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[company_result, date_result])
    db.flush = AsyncMock()

    fetcher = _make_fetcher([])

    stats = await ingest_prices("ENGRO", db, fetcher=fetcher, end_date=end)

    assert stats == {"new_rows": 0, "skipped_rows": 0}
    fetcher.fetch_eod_history.assert_not_awaited()
    db.flush.assert_not_awaited()


# ---------------------------------------------------------------------------
# Company not found → ValueError raised
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ingest_prices_company_not_found_raises() -> None:
    """ValueError is raised when the symbol is not in the companies table."""
    company_result = MagicMock()
    company_result.scalar_one_or_none.return_value = None

    db = AsyncMock()
    db.execute = AsyncMock(return_value=company_result)
    fetcher = _make_fetcher([])

    with pytest.raises(ValueError, match="not found"):
        await ingest_prices("UNKNOWN", db, fetcher=fetcher)

    fetcher.fetch_eod_history.assert_not_awaited()


# ---------------------------------------------------------------------------
# Fetcher returns empty list → no DB insert, flush not called
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ingest_prices_empty_fetch_skips_insert() -> None:
    """If fetcher returns no rows, no INSERT is executed and flush is not called."""
    company = Company(id=1, symbol="ENGRO", name="Engro Corp", is_bank=False, is_active=True)

    company_result = MagicMock()
    company_result.scalar_one_or_none.return_value = company
    date_result = MagicMock()
    date_result.scalar_one_or_none.return_value = None

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[company_result, date_result])
    db.flush = AsyncMock()

    fetcher = _make_fetcher([])

    stats = await ingest_prices("ENGRO", db, fetcher=fetcher, end_date=date(2024, 1, 31))

    assert stats == {"new_rows": 0, "skipped_rows": 0}
    db.flush.assert_not_awaited()


# ---------------------------------------------------------------------------
# Default fetcher is created when none is provided
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ingest_prices_creates_fetcher_if_none() -> None:
    """When no fetcher is passed, a PsxPriceFetcher is instantiated internally."""
    from unittest.mock import patch

    company = Company(id=1, symbol="ENGRO", name="Engro Corp", is_bank=False, is_active=True)

    company_result = MagicMock()
    company_result.scalar_one_or_none.return_value = company
    date_result = MagicMock()
    date_result.scalar_one_or_none.return_value = None

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[company_result, date_result])
    db.flush = AsyncMock()

    mock_fetcher_instance = AsyncMock()
    mock_fetcher_instance.fetch_eod_history = AsyncMock(return_value=[])

    with patch("app.services.ingest.PsxPriceFetcher", return_value=mock_fetcher_instance):
        await ingest_prices("ENGRO", db, end_date=date(2024, 1, 31))

    mock_fetcher_instance.fetch_eod_history.assert_awaited_once()
