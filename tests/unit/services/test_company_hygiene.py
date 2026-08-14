"""Unit tests for company universe hygiene."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.constants import SHELL_SYMBOL_DENYLIST
from app.models.company import LISTING_STATUS_NORMAL, Company
from app.services.company_hygiene_service import (
    deactivate_denylist,
    is_investable_company,
)


def _company(symbol: str, *, active: bool = True, status: str = LISTING_STATUS_NORMAL) -> Company:
    return Company(
        id=1,
        symbol=symbol,
        name=f"{symbol} Ltd",
        sector_id=None,
        is_bank=False,
        is_active=active,
        listing_status=status,
    )


def test_shell_denylist_includes_meta() -> None:
    assert "META" in SHELL_SYMBOL_DENYLIST


def test_is_investable_company_rejects_meta() -> None:
    assert is_investable_company(_company("META")) is False


def test_is_investable_company_accepts_engro() -> None:
    assert is_investable_company(_company("ENGRO")) is True


@pytest.mark.asyncio
async def test_deactivate_denylist_targets_meta() -> None:
    meta = _company("META")
    result_mock = MagicMock()
    result_mock.scalars.return_value.all.return_value = [meta]
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result_mock)

    symbols = await deactivate_denylist(db)

    assert symbols == ["META"]
    assert db.execute.await_count >= 2
