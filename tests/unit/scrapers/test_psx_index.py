"""Unit tests for app/scrapers/psx_index.py."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.scrapers.psx_index import IndexOHLCVRow, parse_index_eod_response


class TestParseIndexEodResponse:
    def test_parses_dps_timeseries_shape(self) -> None:
        # 2024-01-15 and 2024-01-16 UTC
        payload = {
            "data": [
                [1705276800, 72000.0, 150_000_000, 71800.0],
                [1705363200, 72500.0, 160_000_000, 72100.0],
            ]
        }
        rows = parse_index_eod_response(payload, index_symbol="kse100")
        assert len(rows) == 2
        assert rows[0].index_symbol == "KSE100"
        assert rows[0].date == date(2024, 1, 15)
        assert rows[0].close == Decimal("72000.0")
        assert rows[0].open == Decimal("71800.0")
        assert rows[0].volume == 150_000_000
        assert rows[1].close == Decimal("72500.0")

    def test_empty_payload_returns_empty_list(self) -> None:
        assert parse_index_eod_response({}, index_symbol="KSE100") == []

    def test_skips_invalid_rows(self) -> None:
        payload = {"data": [[1705276800, 0, 1], ["bad", 100, 1]]}
        rows = parse_index_eod_response(payload, index_symbol="KSE100")
        assert rows == []
