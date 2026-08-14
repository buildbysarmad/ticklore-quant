"""Unit tests for pipeline freshness helpers."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.pipeline_freshness import (
    _coverage_ok,
    company_fundamentals_scraped_today,
    is_macro_fresh_today,
    pkt_today_start,
)


def test_coverage_ok_full_universe() -> None:
    assert _coverage_ok(90, 100) is True
    assert _coverage_ok(85, 100) is False
    assert _coverage_ok(95, 100) is True


def test_coverage_ok_slack_for_small_gaps() -> None:
    assert _coverage_ok(98, 100) is True  # within 5 slack


@pytest.mark.asyncio
async def test_is_macro_fresh_today_when_row_exists() -> None:
    today = date.today()
    row = MagicMock()
    row.pkr_usd = Decimal("278.5")
    row.sbp_policy_rate = Decimal("15.0")

    result_mock = MagicMock()
    result_mock.scalar_one_or_none.return_value = row
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result_mock)

    assert await is_macro_fresh_today(db) is True


@pytest.mark.asyncio
async def test_is_macro_fresh_today_when_missing() -> None:
    result_mock = MagicMock()
    result_mock.scalar_one_or_none.return_value = None
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result_mock)

    assert await is_macro_fresh_today(db) is False


@pytest.mark.asyncio
async def test_company_fundamentals_scraped_today() -> None:
    since = pkt_today_start()
    scraped = since.replace(hour=10)

    fresh_result = MagicMock()
    fresh_result.scalar_one_or_none.return_value = scraped
    db = AsyncMock()
    db.execute = AsyncMock(return_value=fresh_result)

    assert await company_fundamentals_scraped_today(db, company_id=1) is True


@pytest.mark.asyncio
async def test_company_fundamentals_not_scraped_today() -> None:
    yesterday = datetime.now(timezone.utc).replace(
        year=2020, month=1, day=1, hour=12, minute=0, second=0
    )

    fresh_result = MagicMock()
    fresh_result.scalar_one_or_none.return_value = yesterday
    db = AsyncMock()
    db.execute = AsyncMock(return_value=fresh_result)

    assert await company_fundamentals_scraped_today(db, company_id=1) is False
