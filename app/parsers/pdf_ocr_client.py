"""OCR fallback parser for bank annual report PDFs via the opendataloader satellite.

Called only when pdfplumber fails to locate a standard table.  Posts the PDF URL
and an extraction schema to the opendataloader service and returns a parsed
BankMetricExtract.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

import httpx
import structlog

from app.core.config import settings
from app.parsers.pdf_pdfplumber import BankMetricExtract

_log = structlog.get_logger(__name__)

# Extraction schema sent to opendataloader so it knows which fields to look for
_EXTRACTION_SCHEMA: dict[str, str] = {
    "nim": "Net Interest Margin percentage",
    "npl_ratio": "Non-Performing Loans ratio percentage",
    "car": "Capital Adequacy Ratio percentage",
    "casa_ratio": "CASA Ratio (Current and Savings Account) percentage",
    "cost_to_income": "Cost to Income Ratio percentage",
    "nii": "Net Interest Income amount in PKR",
    "advances": "Total Advances (loans) amount in PKR",
    "deposits": "Total Deposits amount in PKR",
}


def _parse_field(value: object) -> Decimal | None:
    """Convert an arbitrary OCR-returned value to Decimal or None."""
    if value is None:
        return None
    try:
        return Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


async def extract_bank_metrics_ocr(
    pdf_url: str,
    symbol: str,
    fiscal_year: int,
    *,
    client: httpx.AsyncClient | None = None,
) -> BankMetricExtract | None:
    """Extract bank metrics from a scanned PDF via the opendataloader OCR satellite.

    POSTs a JSON payload containing the PDF URL and the extraction schema to
    ``settings.OPENDATALOADER_URL``.  Returns None (and logs a warning) when:
    - ``OPENDATALOADER_URL`` is not configured.
    - The HTTP request fails.
    - The response body cannot be parsed into at least 3 valid numeric fields.

    Args:
        pdf_url:     Publicly accessible URL of the bank annual report PDF.
        symbol:      PSX ticker symbol (used for logging context).
        fiscal_year: Expected fiscal year of the report.
        client:      Optional pre-configured AsyncClient for testing / injection.

    Returns:
        BankMetricExtract on success, None on any failure.
    """
    log = _log.bind(symbol=symbol, fiscal_year=fiscal_year, pdf_url=pdf_url)

    if not settings.OPENDATALOADER_URL:
        log.warning("pdf_ocr_client.extract.not_configured")
        return None

    ocr_url = settings.OPENDATALOADER_URL.rstrip("/") + "/extract"
    log.info("pdf_ocr_client.extract.start", ocr_url=ocr_url)

    payload = {
        "pdf_url": pdf_url,
        "symbol": symbol,
        "fiscal_year": fiscal_year,
        "schema": _EXTRACTION_SCHEMA,
    }

    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient(
            follow_redirects=True,
            timeout=httpx.Timeout(120.0),  # OCR can be slow
        )

    try:
        try:
            response = await client.post(ocr_url, json=payload)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            log.error(
                "pdf_ocr_client.extract.http_error",
                status=exc.response.status_code,
                error=str(exc),
            )
            return None
        except httpx.RequestError as exc:
            log.error("pdf_ocr_client.extract.request_error", error=str(exc))
            return None
    finally:
        if owns_client:
            await client.aclose()

    try:
        data: dict = response.json()
    except Exception as exc:
        log.error("pdf_ocr_client.extract.json_error", error=str(exc))
        return None

    # The service may return results nested under a 'data' or 'metrics' key
    if "data" in data:
        data = data["data"]
    elif "metrics" in data:
        data = data["metrics"]

    nim = _parse_field(data.get("nim"))
    npl_ratio = _parse_field(data.get("npl_ratio"))
    car = _parse_field(data.get("car"))
    casa_ratio = _parse_field(data.get("casa_ratio"))
    cost_to_income = _parse_field(data.get("cost_to_income"))
    nii = _parse_field(data.get("nii"))
    advances = _parse_field(data.get("advances"))
    deposits = _parse_field(data.get("deposits"))

    non_null_count = sum(
        1
        for v in (nim, npl_ratio, car, casa_ratio, cost_to_income, nii, advances, deposits)
        if v is not None
    )

    if non_null_count < 3:  # noqa: PLR2004
        log.warning(
            "pdf_ocr_client.extract.insufficient_fields",
            non_null_count=non_null_count,
        )
        return None

    extract = BankMetricExtract(
        symbol=symbol,
        fiscal_year=fiscal_year,
        nim=nim,
        npl_ratio=npl_ratio,
        car=car,
        casa_ratio=casa_ratio,
        cost_to_income=cost_to_income,
        nii=nii,
        advances=advances,
        deposits=deposits,
        source="pdf_ocr",
    )

    log.info(
        "pdf_ocr_client.extract.complete",
        symbol=symbol,
        fiscal_year=fiscal_year,
        fields_extracted=non_null_count,
    )
    return extract
