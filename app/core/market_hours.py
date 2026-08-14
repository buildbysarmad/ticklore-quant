"""PSX market session helpers (Asia/Karachi) — mirrors Ticklore packages/shared/src/market.ts."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

_PKT = ZoneInfo("Asia/Karachi")

PSX_PRE_MARKET_START_MINUTES = 9 * 60
PSX_MARKET_OPEN_MINUTES = 9 * 60 + 15
PSX_WEEKDAY_CLOSE_MINUTES = 15 * 60 + 30
PSX_FRIDAY_FIRST_CLOSE_MINUTES = 12 * 60
PSX_FRIDAY_SECOND_PRE_MARKET_START_MINUTES = 14 * 60 + 15
PSX_FRIDAY_SECOND_OPEN_MINUTES = 14 * 60 + 30
PSX_FRIDAY_CLOSE_MINUTES = 16 * 60 + 30
PSX_WEEKDAY_POST_CLOSE_START_MINUTES = 15 * 60 + 30
PSX_WEEKDAY_POST_CLOSE_END_MINUTES = 15 * 60 + 45
PSX_FRIDAY_POST_CLOSE_START_MINUTES = 16 * 60 + 30
PSX_FRIDAY_POST_CLOSE_END_MINUTES = 16 * 60 + 45


def _pk_parts(at: datetime | None = None) -> tuple[int, int]:
    dt = at if at is not None else datetime.now(_PKT)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_PKT)
    else:
        dt = dt.astimezone(_PKT)
    day = dt.weekday()  # Mon=0 … Sun=6
    # Convert to Sun=0 style for parity with JS getUTCDay
    js_day = (day + 1) % 7
    minutes = dt.hour * 60 + dt.minute
    return js_day, minutes


def _is_weekday(day: int) -> bool:
    return 1 <= day <= 5


def _in_range(minutes: int, start: int, end: int) -> bool:
    return start <= minutes < end


def _is_trading_session(day: int, minutes: int) -> bool:
    if not _is_weekday(day):
        return False
    if minutes < PSX_MARKET_OPEN_MINUTES:
        return False
    if day == 5:
        return (
            _in_range(minutes, PSX_MARKET_OPEN_MINUTES, PSX_FRIDAY_FIRST_CLOSE_MINUTES)
            or _in_range(minutes, PSX_FRIDAY_SECOND_OPEN_MINUTES, PSX_FRIDAY_CLOSE_MINUTES)
        )
    return _in_range(minutes, PSX_MARKET_OPEN_MINUTES, PSX_WEEKDAY_CLOSE_MINUTES)


def is_psx_market_open(at: datetime | None = None) -> bool:
    day, minutes = _pk_parts(at)
    return _is_trading_session(day, minutes)


def pkt_today_date(at: datetime | None = None) -> date:
    dt = at if at is not None else datetime.now(_PKT)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_PKT)
    else:
        dt = dt.astimezone(_PKT)
    return dt.date()


def last_trading_session_date(at: datetime | None = None) -> date:
    """Latest session whose EOD bar should exist (Fri bar through weekend)."""
    today = pkt_today_date(at)
    target = today
    while target.weekday() >= 5:
        target -= timedelta(days=1)
    if is_psx_market_open(at):
        # Intraday — last complete session is previous trading day
        target -= timedelta(days=1)
        while target.weekday() >= 5:
            target -= timedelta(days=1)
    return target
