"""Tests for PSX market hours helpers."""

from datetime import datetime
from zoneinfo import ZoneInfo

from app.core.market_hours import (
    is_psx_market_open,
    last_trading_session_date,
    pkt_today_date,
)

_PKT = ZoneInfo("Asia/Karachi")


def test_pkt_today_date() -> None:
    dt = datetime(2026, 3, 9, 10, 0, tzinfo=_PKT)
    assert pkt_today_date(dt).isoformat() == "2026-03-09"


def test_is_psx_market_open_during_session() -> None:
    dt = datetime(2026, 3, 9, 10, 0, tzinfo=_PKT)
    assert is_psx_market_open(dt) is True


def test_is_psx_market_open_after_close() -> None:
    dt = datetime(2026, 3, 9, 16, 0, tzinfo=_PKT)
    assert is_psx_market_open(dt) is False


def test_last_trading_session_date_intraday() -> None:
    dt = datetime(2026, 3, 9, 10, 0, tzinfo=_PKT)
    assert last_trading_session_date(dt).isoformat() == "2026-03-06"


def test_last_trading_session_date_after_close() -> None:
    dt = datetime(2026, 3, 9, 16, 0, tzinfo=_PKT)
    assert last_trading_session_date(dt).isoformat() == "2026-03-09"
