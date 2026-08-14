"""Jinja formatting filters — every number in the UI goes through these.

pkfinance balance-sheet / income-statement values arrive denominated in
millions of PKR ("Net Sales M"), so rupees_mn() treats its input as millions.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

_DASH = "—"


def _f(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def rupees_mn(value: Any) -> str:
    """Format a value already denominated in PKR millions: 'Rs 12,345M' / 'Rs 1.2B'."""
    v = _f(value)
    if v is None:
        return _DASH
    sign = "-" if v < 0 else ""
    v = abs(v)
    if v >= 1_000_000:
        return f"{sign}Rs {v / 1_000_000:,.2f}T"
    if v >= 1_000:
        return f"{sign}Rs {v / 1_000:,.1f}B"
    return f"{sign}Rs {v:,.0f}M"


def rupees(value: Any, dp: int = 2) -> str:
    """Format an absolute PKR amount (prices, EPS): 'Rs 1,234.56'."""
    v = _f(value)
    if v is None:
        return _DASH
    return f"Rs {v:,.{dp}f}"


def pct(value: Any, dp: int = 1) -> str:
    """Format a percentage value that is already ×100 (e.g. 12.3 → '12.3%')."""
    v = _f(value)
    if v is None:
        return _DASH
    return f"{v:,.{dp}f}%"


def ratio(value: Any, dp: int = 2) -> str:
    """Format a multiple: '1.24x'."""
    v = _f(value)
    if v is None:
        return _DASH
    return f"{v:,.{dp}f}x"


def num(value: Any, dp: int = 0) -> str:
    v = _f(value)
    if v is None:
        return _DASH
    return f"{v:,.{dp}f}"


def score(value: Any) -> str:
    """Composite / pillar score, 1 decimal."""
    v = _f(value)
    if v is None:
        return _DASH
    return f"{v:.1f}"


def delta(value: Any, dp: int = 1) -> str:
    """Signed delta: '+3.2' / '−1.4' / '0.0'."""
    v = _f(value)
    if v is None:
        return _DASH
    if v > 0:
        return f"+{v:.{dp}f}"
    if v < 0:
        return f"\u2212{abs(v):.{dp}f}"
    return f"0.{'0' * dp}"


def compact_volume(value: Any) -> str:
    """Share volume: '12.4M' / '830K'."""
    v = _f(value)
    if v is None:
        return _DASH
    if v >= 1_000_000_000:
        return f"{v / 1_000_000_000:,.1f}B"
    if v >= 1_000_000:
        return f"{v / 1_000_000:,.1f}M"
    if v >= 1_000:
        return f"{v / 1_000:,.0f}K"
    return f"{v:,.0f}"


def reldate(value: Any) -> str:
    """Relative freshness: 'today' / 'yesterday' / '5d ago' / '2026-03-01'."""
    if value is None:
        return _DASH
    if isinstance(value, datetime):
        d = value.date() if value.tzinfo is None else value.astimezone(timezone.utc).date()
    elif isinstance(value, date):
        d = value
    else:
        return str(value)
    days = (date.today() - d).days
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 30:
        return f"{days}d ago"
    return d.isoformat()


def dmy(value: Any) -> str:
    """Short absolute date: '19 Jul 2026'."""
    if value is None:
        return _DASH
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.strftime("%d %b %Y")
    return str(value)


FILTERS = {
    "rupees_mn": rupees_mn,
    "rupees": rupees,
    "pct": pct,
    "ratio": ratio,
    "num": num,
    "score": score,
    "delta": delta,
    "compact_volume": compact_volume,
    "reldate": reldate,
    "dmy": dmy,
}
