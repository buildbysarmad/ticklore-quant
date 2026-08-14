"""Unit tests for bank PDF pipeline quality gates and discovery helpers."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.parsers.pdf_pdfplumber import BankMetricExtract
from app.services.bank_pdf_pipeline import is_acceptable_bank_extract


def _extract(**kwargs: object) -> BankMetricExtract:
    defaults = {
        "symbol": "HBL",
        "fiscal_year": 2024,
        "nim": Decimal("4.5"),
        "npl_ratio": Decimal("7.2"),
        "car": Decimal("18.0"),
        "casa_ratio": Decimal("82.0"),
        "cost_to_income": Decimal("45.0"),
        "nii": Decimal("120000"),
        "advances": Decimal("900000"),
        "deposits": Decimal("1100000"),
        "source": "pdf_pdfplumber",
    }
    defaults.update(kwargs)
    return BankMetricExtract(**defaults)  # type: ignore[arg-type]


class TestIsAcceptableBankExtract:
    def test_accepts_full_core_metrics(self) -> None:
        ok, reason = is_acceptable_bank_extract(_extract())
        assert ok is True
        assert reason == ""

    def test_rejects_sparse_extract(self) -> None:
        ok, reason = is_acceptable_bank_extract(
            _extract(nim=None, npl_ratio=None, car=None, casa_ratio=Decimal("80"))
        )
        assert ok is False
        assert "only 1/4" in reason

    def test_accepts_three_of_four_core_metrics(self) -> None:
        ok, _ = is_acceptable_bank_extract(_extract(casa_ratio=None))
        assert ok is True

    def test_accepts_two_core_with_supporting_metrics(self) -> None:
        ok, reason = is_acceptable_bank_extract(
            _extract(
                nim=None,
                casa_ratio=None,
                cost_to_income=Decimal("55.6"),
                nii=Decimal("275501"),
                advances=Decimal("2076777"),
                deposits=Decimal("5546000"),
            )
        )
        assert ok is True
        assert reason == ""

    def test_rejects_implausible_nim(self) -> None:
        ok, reason = is_acceptable_bank_extract(_extract(nim=Decimal("99")))
        assert ok is False
        assert "plausible" in reason


@pytest.mark.asyncio
async def test_discover_and_queue_skips_existing_metrics() -> None:
    from app.services.bank_pdf_pipeline import discover_and_queue_bank_pdfs

    bank = MagicMock()
    bank.id = 1
    bank.symbol = "HBL"

    db = AsyncMock()
    bank_result = MagicMock()
    bank_result.scalars.return_value.all.return_value = [bank]
    bm_result = MagicMock()
    bm_result.all.return_value = [(1, 2024)]
    job_result = MagicMock()
    job_result.scalars.return_value.all.return_value = []
    db.execute = AsyncMock(side_effect=[bank_result, bm_result, job_result])

    listing = MagicMock()
    listing.fiscal_year = 2024
    listing.pdf_url = "https://example.com/hbl.pdf"

    with patch(
        "app.services.bank_pdf_pipeline.discover_bank_pdfs",
        new=AsyncMock(return_value=[listing]),
    ):
        result = await discover_and_queue_bank_pdfs(db, max_years_per_bank=2)

    assert result.queued == 0
    assert result.banks_checked == 1
