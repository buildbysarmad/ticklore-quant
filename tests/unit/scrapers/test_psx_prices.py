"""Unit tests for PsxPriceFetcher (psxdata library mocked)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pandas as pd
import pytest

from app.scrapers.psx_prices import OHLCVRow, PsxPriceFetcher


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def fetcher() -> PsxPriceFetcher:
    """Fresh PsxPriceFetcher with no pre-initialised client."""
    return PsxPriceFetcher()


@pytest.fixture
def sample_df() -> pd.DataFrame:
    """Two-row OHLCV DataFrame matching psxdata column schema."""
    return pd.DataFrame(
        [
            {
                "date": pd.Timestamp("2024-01-15"),
                "open": 450.0,
                "high": 460.0,
                "low": 448.0,
                "close": 455.0,
                "volume": 100_000,
                "is_anomaly": False,
            },
            {
                "date": pd.Timestamp("2024-01-16"),
                "open": 455.0,
                "high": 465.0,
                "low": 452.0,
                "close": 462.0,
                "volume": 120_000,
                "is_anomaly": False,
            },
        ]
    )


def _mock_client(df: pd.DataFrame) -> MagicMock:
    client = MagicMock()
    client.stocks.return_value = df
    return client


# ---------------------------------------------------------------------------
# AC1 — psxdata imports without error
# ---------------------------------------------------------------------------


def test_psxdata_importable() -> None:
    """AC1: psxdata library can be imported."""
    import psxdata  # noqa: F401

    from psxdata import PSXClient  # noqa: F401


# ---------------------------------------------------------------------------
# AC2 — fetch_eod_history with mocked psxdata returns typed list
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_returns_ohlcv_list(
    fetcher: PsxPriceFetcher, sample_df: pd.DataFrame
) -> None:
    """AC2: fetch_eod_history with mocked psxdata client returns list[OHLCVRow]."""
    fetcher._client = _mock_client(sample_df)

    result = await fetcher.fetch_eod_history("ENGRO", date(2024, 1, 15), date(2024, 1, 16))

    assert len(result) == 2
    assert all(isinstance(r, OHLCVRow) for r in result)

    first = result[0]
    assert first.symbol == "ENGRO"
    assert first.date == date(2024, 1, 15)
    assert first.close == Decimal("455.0")
    assert first.open == Decimal("450.0")
    assert first.high == Decimal("460.0")
    assert first.low == Decimal("448.0")
    assert first.volume == 100_000


# ---------------------------------------------------------------------------
# AC7 — delta-fetch: fetcher is called with correct date range
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_passes_correct_date_range(
    fetcher: PsxPriceFetcher, sample_df: pd.DataFrame
) -> None:
    """AC7: the psxdata client is called with the exact start/end dates provided."""
    mock_client = _mock_client(sample_df)
    fetcher._client = mock_client

    start = date(2024, 1, 16)
    end = date(2024, 12, 31)
    await fetcher.fetch_eod_history("ENGRO", start, end)

    mock_client.stocks.assert_called_once_with("ENGRO", str(start), str(end))


# ---------------------------------------------------------------------------
# Symbol normalisation — input is always uppercased
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_symbol_uppercased(
    fetcher: PsxPriceFetcher, sample_df: pd.DataFrame
) -> None:
    """Lowercase symbol input is uppercased in call to psxdata and in OHLCVRow."""
    mock_client = _mock_client(sample_df)
    fetcher._client = mock_client

    result = await fetcher.fetch_eod_history("engro", date(2024, 1, 15), date(2024, 1, 16))

    mock_client.stocks.assert_called_once_with("ENGRO", str(date(2024, 1, 15)), str(date(2024, 1, 16)))
    assert all(r.symbol == "ENGRO" for r in result)


# ---------------------------------------------------------------------------
# Empty DataFrame → empty list
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_empty_df_returns_empty_list(fetcher: PsxPriceFetcher) -> None:
    """psxdata returning an empty DataFrame yields an empty list (no crash)."""
    fetcher._client = _mock_client(pd.DataFrame())

    result = await fetcher.fetch_eod_history("ENGRO", date(2024, 1, 1), date(2024, 1, 31))
    assert result == []


# ---------------------------------------------------------------------------
# psxdata library exception → log + return empty list (do not propagate)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_psxdata_error_returns_empty_list(fetcher: PsxPriceFetcher) -> None:
    """PSXDataError is caught, logged, and returns empty list instead of raising."""
    from psxdata.exceptions import PSXConnectionError

    mock_client = MagicMock()
    mock_client.stocks.side_effect = PSXConnectionError("timeout")
    fetcher._client = mock_client

    result = await fetcher.fetch_eod_history("ENGRO", date(2024, 1, 1), date(2024, 1, 31))
    assert result == []


@pytest.mark.asyncio
async def test_fetch_unexpected_error_returns_empty_list(fetcher: PsxPriceFetcher) -> None:
    """Unexpected (non-psxdata) exceptions are also caught and return empty list."""
    mock_client = MagicMock()
    mock_client.stocks.side_effect = RuntimeError("unexpected network failure")
    fetcher._client = mock_client

    result = await fetcher.fetch_eod_history("ENGRO", date(2024, 1, 1), date(2024, 1, 31))
    assert result == []


@pytest.mark.asyncio
async def test_fetch_invalid_symbol_error_returns_empty_list(fetcher: PsxPriceFetcher) -> None:
    """InvalidSymbolError (psxdata subclass) is caught and returns empty list."""
    from psxdata.exceptions import InvalidSymbolError

    mock_client = MagicMock()
    mock_client.stocks.side_effect = InvalidSymbolError("BOGUS")
    fetcher._client = mock_client

    result = await fetcher.fetch_eod_history("BOGUS", date(2024, 1, 1), date(2024, 1, 31))
    assert result == []


# ---------------------------------------------------------------------------
# NaN close price → row skipped
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_nan_close_skipped(fetcher: PsxPriceFetcher) -> None:
    """Rows where close is NaN are skipped; valid rows are still returned."""
    df = pd.DataFrame(
        [
            {
                "date": pd.Timestamp("2024-01-15"),
                "open": 450.0,
                "high": 460.0,
                "low": 448.0,
                "close": float("nan"),
                "volume": 100_000,
                "is_anomaly": False,
            },
            {
                "date": pd.Timestamp("2024-01-16"),
                "open": 455.0,
                "high": 465.0,
                "low": 452.0,
                "close": 462.0,
                "volume": 120_000,
                "is_anomaly": False,
            },
        ]
    )
    fetcher._client = _mock_client(df)

    result = await fetcher.fetch_eod_history("ENGRO", date(2024, 1, 15), date(2024, 1, 16))

    assert len(result) == 1
    assert result[0].date == date(2024, 1, 16)


# ---------------------------------------------------------------------------
# None volume → volume field is None (not 0)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_nan_volume_becomes_none(fetcher: PsxPriceFetcher) -> None:
    """NaN volume values are converted to None rather than raising."""
    df = pd.DataFrame(
        [
            {
                "date": pd.Timestamp("2024-01-15"),
                "open": 450.0,
                "high": 460.0,
                "low": 448.0,
                "close": 455.0,
                "volume": float("nan"),
                "is_anomaly": False,
            }
        ]
    )
    fetcher._client = _mock_client(df)

    result = await fetcher.fetch_eod_history("ENGRO", date(2024, 1, 15), date(2024, 1, 15))

    assert len(result) == 1
    assert result[0].volume is None
