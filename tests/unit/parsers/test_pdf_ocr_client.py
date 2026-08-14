"""Unit tests for app/parsers/pdf_ocr_client.py — acceptance criterion 4."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.parsers.pdf_ocr_client import extract_bank_metrics_ocr
from app.parsers.pdf_pdfplumber import BankMetricExtract


_FULL_OCR_RESPONSE: dict = {
    "nim": "4.5",
    "npl_ratio": "7.1",
    "car": "15.2",
    "casa_ratio": "45.0",
    "cost_to_income": "55.0",
    "nii": "45123456",
    "advances": "1234567890",
    "deposits": "2345678901",
}


def _make_mock_response(payload: dict, status_code: int = 200) -> MagicMock:
    mock = MagicMock()
    mock.json.return_value = payload
    mock.raise_for_status = MagicMock()
    if status_code != 200:
        mock.raise_for_status.side_effect = httpx.HTTPStatusError(
            "Error", request=MagicMock(), response=MagicMock(status_code=status_code)
        )
    return mock


class TestExtractBankMetricsOcr:
    @pytest.mark.asyncio
    async def test_returns_none_when_not_configured(self) -> None:
        """Returns None if OPENDATALOADER_URL is not set."""
        with patch("app.parsers.pdf_ocr_client.settings") as mock_settings:
            mock_settings.OPENDATALOADER_URL = None
            result = await extract_bank_metrics_ocr("https://example.com/hbl.pdf", "HBL", 2023)
        assert result is None

    @pytest.mark.asyncio
    async def test_returns_bank_metric_extract_on_success(self) -> None:
        """Acceptance criterion 4: OCR fallback called and returns BankMetricExtract."""
        mock_response = _make_mock_response(_FULL_OCR_RESPONSE)
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("app.parsers.pdf_ocr_client.settings") as mock_settings:
            mock_settings.OPENDATALOADER_URL = "http://localhost:7000"
            result = await extract_bank_metrics_ocr(
                "https://example.com/hbl.pdf", "HBL", 2023, client=mock_client
            )

        assert result is not None
        assert isinstance(result, BankMetricExtract)
        assert result.nim == Decimal("4.5")
        assert result.npl_ratio == Decimal("7.1")
        assert result.car == Decimal("15.2")
        assert result.source == "pdf_ocr"

    @pytest.mark.asyncio
    async def test_source_is_pdf_ocr(self) -> None:
        mock_response = _make_mock_response(_FULL_OCR_RESPONSE)
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("app.parsers.pdf_ocr_client.settings") as mock_settings:
            mock_settings.OPENDATALOADER_URL = "http://localhost:7000"
            result = await extract_bank_metrics_ocr(
                "https://example.com/hbl.pdf", "HBL", 2023, client=mock_client
            )

        assert result is not None
        assert result.source == "pdf_ocr"

    @pytest.mark.asyncio
    async def test_http_error_returns_none(self) -> None:
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.post = AsyncMock(
            side_effect=httpx.HTTPStatusError(
                "500", request=MagicMock(), response=MagicMock(status_code=500)
            )
        )

        with patch("app.parsers.pdf_ocr_client.settings") as mock_settings:
            mock_settings.OPENDATALOADER_URL = "http://localhost:7000"
            result = await extract_bank_metrics_ocr(
                "https://example.com/hbl.pdf", "HBL", 2023, client=mock_client
            )

        assert result is None

    @pytest.mark.asyncio
    async def test_request_error_returns_none(self) -> None:
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.post = AsyncMock(
            side_effect=httpx.RequestError("Timeout", request=MagicMock())
        )

        with patch("app.parsers.pdf_ocr_client.settings") as mock_settings:
            mock_settings.OPENDATALOADER_URL = "http://localhost:7000"
            result = await extract_bank_metrics_ocr(
                "https://example.com/hbl.pdf", "HBL", 2023, client=mock_client
            )

        assert result is None

    @pytest.mark.asyncio
    async def test_insufficient_fields_returns_none(self) -> None:
        """Returns None when fewer than 3 valid fields extracted."""
        sparse_response = {"nim": "4.5", "npl_ratio": None, "car": None}
        mock_response = _make_mock_response(sparse_response)
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("app.parsers.pdf_ocr_client.settings") as mock_settings:
            mock_settings.OPENDATALOADER_URL = "http://localhost:7000"
            result = await extract_bank_metrics_ocr(
                "https://example.com/hbl.pdf", "HBL", 2023, client=mock_client
            )

        assert result is None

    @pytest.mark.asyncio
    async def test_handles_data_key_wrapper(self) -> None:
        """OCR service may wrap results under 'data' key."""
        wrapped_response = {"data": _FULL_OCR_RESPONSE}
        mock_response = _make_mock_response(wrapped_response)
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("app.parsers.pdf_ocr_client.settings") as mock_settings:
            mock_settings.OPENDATALOADER_URL = "http://localhost:7000"
            result = await extract_bank_metrics_ocr(
                "https://example.com/hbl.pdf", "HBL", 2023, client=mock_client
            )

        assert result is not None
        assert result.nim == Decimal("4.5")

    @pytest.mark.asyncio
    async def test_handles_metrics_key_wrapper(self) -> None:
        """OCR service may wrap results under 'metrics' key."""
        wrapped_response = {"metrics": _FULL_OCR_RESPONSE}
        mock_response = _make_mock_response(wrapped_response)
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("app.parsers.pdf_ocr_client.settings") as mock_settings:
            mock_settings.OPENDATALOADER_URL = "http://localhost:7000"
            result = await extract_bank_metrics_ocr(
                "https://example.com/hbl.pdf", "HBL", 2023, client=mock_client
            )

        assert result is not None

    @pytest.mark.asyncio
    async def test_symbol_and_fiscal_year_embedded(self) -> None:
        mock_response = _make_mock_response(_FULL_OCR_RESPONSE)
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("app.parsers.pdf_ocr_client.settings") as mock_settings:
            mock_settings.OPENDATALOADER_URL = "http://localhost:7000"
            result = await extract_bank_metrics_ocr(
                "https://example.com/hbl.pdf", "HBL", 2023, client=mock_client
            )

        assert result is not None
        assert result.symbol == "HBL"
        assert result.fiscal_year == 2023
