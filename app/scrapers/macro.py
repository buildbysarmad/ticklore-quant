"""Macro data fetchers: SBP policy rate, PBS CPI, and PKR/USD (SBP M2M)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import httpx
import structlog
from bs4 import BeautifulSoup
from lxml import etree

from app.core.constants import PBS_CPI_URL, SBP_FX_URL, SBP_MONETARY_URL

_log = structlog.get_logger(__name__)

_DATE_FORMATS = (
    "%B %d, %Y",   # January 27, 2025
    "%d-%b-%Y",    # 27-Jan-2025
    "%d %B %Y",    # 27 January 2025
    "%Y-%m-%d",    # 2025-01-27
    "%d/%m/%Y",    # 27/01/2025
    "%B %Y",       # January 2025  → first of month
    "%b-%Y",       # Jan-2025      → first of month
    "%b %Y",       # Jan 2025      → first of month
)


@dataclass(frozen=True)
class MacroRateResult:
    rate: Decimal
    effective_date: date
    source_url: str


@dataclass(frozen=True)
class MacroCpiResult:
    cpi_yoy: Decimal
    cpi_mom: Decimal
    reference_month: date


@dataclass(frozen=True)
class MacroFxResult:
    pkr_per_usd: Decimal
    rate_date: date


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _clean_decimal(text: str) -> Decimal:
    """Strip whitespace, %, commas and return Decimal. Raises InvalidOperation on failure."""
    cleaned = re.sub(r"[%,\s]", "", text.strip())
    return Decimal(cleaned)


def _try_parse_date(text: str) -> date | None:
    """Try to parse a date string against all known formats. Returns None on failure."""
    text = text.strip()
    for fmt in _DATE_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
            if fmt in ("%B %Y", "%b-%Y", "%b %Y"):
                return parsed.replace(day=1).date()
            return parsed.date()
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# HTML/XML parsers (pure functions — testable without network)
# ---------------------------------------------------------------------------

def _parse_sbp_html(html: str) -> tuple[Decimal, date]:
    """Extract the policy rate and MPC decision date from the SBP ecodata page.

    The redesigned SBP site (sbp.org.pk/ecodata/kibor.asp) shows the policy
    rate in a div ("SBP Policy Rate 11.50% p.a.") and the latest MPC
    decision date in text like "Policy Decision On June 15, 2026".

    Raises:
        ValueError: If rate or date cannot be found.
    """
    soup = BeautifulSoup(html, "lxml")
    text = soup.get_text(separator=" ", strip=True)

    # Extract policy rate: "SBP Policy Rate 11.50% p.a." or "Policy Rate 11.50%"
    rate_m = re.search(r"Policy\s+Rate\s*(\d+(?:\.\d+)?)\s*%", text, re.IGNORECASE)
    if not rate_m:
        raise ValueError("Could not find SBP Policy Rate percentage in page text.")

    try:
        rate = Decimal(rate_m.group(1))
    except InvalidOperation as exc:
        raise ValueError(f"Invalid policy rate value: {rate_m.group(1)}") from exc

    # Extract MPC decision date: "Policy Decision On June 15, 2026"
    date_m = re.search(
        r"Policy\s+Decision\s*On\s+(\w+\s+\d{1,2},?\s+\d{4})", text, re.IGNORECASE
    )
    if date_m:
        effective_date = _try_parse_date(date_m.group(1))
        if effective_date is not None:
            return rate, effective_date

    # Fallback: look for "effective from DD-Mon-YYYY" or similar
    date_m2 = re.search(
        r"effective\s+(?:from\s+)?(\d{1,2}[\s\-]\w+[\s\-]\d{4})", text, re.IGNORECASE
    )
    if date_m2:
        effective_date = _try_parse_date(date_m2.group(1))
        if effective_date is not None:
            return rate, effective_date

    # Last resort: use today's date with the rate (rate is still valuable)
    raise ValueError("Found policy rate but could not extract MPC decision date.")


def _parse_pbs_cpi_xml(xml_bytes: bytes) -> tuple[Decimal, Decimal, date]:
    """Extract CPI YoY% and MoM% from PBS SDMX XML data.

    The PBS CPI endpoint returns SDMX-ML with monthly CPI index values
    (indicator=PCPI_IX). We compute YoY and MoM from the raw indices.

    Raises:
        ValueError: If CPI figures cannot be computed.
    """
    try:
        root = etree.fromstring(xml_bytes)
    except etree.XMLSyntaxError as exc:
        raise ValueError(f"PBS CPI response is not valid XML: {exc}") from exc

    # Find the overall CPI series (PCPI_IX) across all namespaces
    obs_data: dict[str, float] = {}
    for elem in root.iter():
        if "Series" in elem.tag and elem.get("INDICATOR") == "PCPI_IX":
            for obs in elem:
                if "Obs" in obs.tag:
                    period = obs.get("TIME_PERIOD")
                    value = obs.get("OBS_VALUE")
                    if period and value:
                        try:
                            obs_data[period] = float(value)
                        except ValueError:
                            continue
            break

    if len(obs_data) < 13:
        raise ValueError(
            f"Not enough CPI data points to compute YoY (got {len(obs_data)}, need 13)."
        )

    sorted_periods = sorted(obs_data.keys())
    latest_period = sorted_periods[-1]
    prev_period = sorted_periods[-2]

    latest_val = obs_data[latest_period]
    prev_val = obs_data[prev_period]

    # MoM = (latest - previous_month) / previous_month * 100
    mom = round((latest_val - prev_val) / prev_val * 100, 2)

    # YoY = (latest - same_month_last_year) / same_month_last_year * 100
    year, month = latest_period.split("-")
    prev_year_key = f"{int(year) - 1}-{month}"
    if prev_year_key not in obs_data:
        raise ValueError(
            f"Cannot compute YoY: no data for {prev_year_key}."
        )
    prev_year_val = obs_data[prev_year_key]
    yoy = round((latest_val - prev_year_val) / prev_year_val * 100, 2)

    # Reference month: first day of latest period
    ref_date = datetime.strptime(latest_period, "%Y-%m").replace(day=1).date()

    return Decimal(str(yoy)), Decimal(str(mom)), ref_date


def _parse_sbp_fx_html(html: str) -> tuple[Decimal, date]:
    """Extract PKR/USD M2M rate and date from SBP exchange rate page.

    The page shows "As on DD- Month - YYYY" and "M2M Revaluation Rate" with
    the numeric value.

    Raises:
        ValueError: If rate or date cannot be found.
    """
    soup = BeautifulSoup(html, "lxml")
    text = soup.get_text(separator=" ", strip=True)

    # Find date: "As on 24- June - 2026" or "As on 02- Jul - 2026"
    date_m = re.search(
        r"As\s+on\s+(\d{1,2})\s*-\s*(\w+)\s*-\s*(\d{4})", text
    )
    if not date_m:
        raise ValueError("Could not find exchange rate date on SBP page.")

    day, month_str, year = date_m.group(1), date_m.group(2), date_m.group(3)
    rate_date = _try_parse_date(f"{day} {month_str} {year}")
    if rate_date is None:
        # Try alternate format
        rate_date = _try_parse_date(f"{day}-{month_str}-{year}")
    if rate_date is None:
        raise ValueError(f"Could not parse exchange rate date: {day}-{month_str}-{year}")

    # Find M2M rate: "M2M Revaluation Rate 278.1537"
    rate_m = re.search(r"M2M\s+Revaluation\s+Rate\s*(\d+\.\d+)", text, re.IGNORECASE)
    if not rate_m:
        raise ValueError("Could not find M2M Revaluation Rate on SBP page.")

    try:
        pkr_rate = Decimal(rate_m.group(1))
    except InvalidOperation as exc:
        raise ValueError(f"Invalid M2M rate value: {rate_m.group(1)}") from exc

    return pkr_rate, rate_date


# ---------------------------------------------------------------------------
# Public async fetchers
# ---------------------------------------------------------------------------

async def fetch_policy_rate() -> MacroRateResult:
    """Scrape the SBP ecodata page for the current policy rate + MPC decision date.

    Raises:
        httpx.HTTPStatusError: On non-2xx HTTP responses.
        httpx.RequestError:    On connection / timeout errors.
        ValueError:            If HTML cannot be parsed for rate and date.
    """
    log = _log.bind(source="sbp", url=SBP_MONETARY_URL)
    log.info("macro.fetch_policy_rate.start")

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(30.0)) as client:
            response = await client.get(SBP_MONETARY_URL)
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        log.error(
            "macro.fetch_policy_rate.http_error",
            status=exc.response.status_code,
            error=str(exc),
        )
        raise
    except httpx.RequestError as exc:
        log.error("macro.fetch_policy_rate.request_error", error=str(exc))
        raise

    try:
        rate, effective_date = _parse_sbp_html(response.text)
    except ValueError as exc:
        log.error("macro.fetch_policy_rate.parse_error", error=str(exc))
        raise

    log.info(
        "macro.fetch_policy_rate.success",
        rate=str(rate),
        effective_date=str(effective_date),
    )
    return MacroRateResult(rate=rate, effective_date=effective_date, source_url=SBP_MONETARY_URL)


async def fetch_cpi() -> MacroCpiResult:
    """Fetch PBS CPI SDMX data and compute YoY and MoM inflation rates.

    Raises:
        httpx.HTTPStatusError: On non-2xx HTTP responses.
        httpx.RequestError:    On connection / timeout errors.
        ValueError:            If XML cannot be parsed for CPI figures.
    """
    log = _log.bind(source="pbs", url=PBS_CPI_URL)
    log.info("macro.fetch_cpi.start")

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(30.0)) as client:
            response = await client.get(PBS_CPI_URL)
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        log.error(
            "macro.fetch_cpi.http_error",
            status=exc.response.status_code,
            error=str(exc),
        )
        raise
    except httpx.RequestError as exc:
        log.error("macro.fetch_cpi.request_error", error=str(exc))
        raise

    try:
        cpi_yoy, cpi_mom, reference_month = _parse_pbs_cpi_xml(response.content)
    except ValueError as exc:
        log.error("macro.fetch_cpi.parse_error", error=str(exc))
        raise

    log.info(
        "macro.fetch_cpi.success",
        cpi_yoy=str(cpi_yoy),
        cpi_mom=str(cpi_mom),
        reference_month=str(reference_month),
    )
    return MacroCpiResult(cpi_yoy=cpi_yoy, cpi_mom=cpi_mom, reference_month=reference_month)


async def fetch_pkr_usd() -> MacroFxResult | None:
    """Fetch the PKR/USD rate from SBP's M2M exchange rate page.

    Returns None (and logs a warning) on any HTTP or parse error so that a
    transient outage does not abort the full macro ingest.
    """
    log = _log.bind(source="sbp_fx", url=SBP_FX_URL)
    log.info("macro.fetch_pkr_usd.start")

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(30.0)) as client:
            response = await client.get(SBP_FX_URL)
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        log.warning(
            "macro.fetch_pkr_usd.http_error",
            status=exc.response.status_code,
            error=str(exc),
        )
        return None
    except httpx.RequestError as exc:
        log.warning("macro.fetch_pkr_usd.request_error", error=str(exc))
        return None

    try:
        pkr_rate, rate_date = _parse_sbp_fx_html(response.text)
    except ValueError as exc:
        log.warning("macro.fetch_pkr_usd.parse_error", error=str(exc))
        return None

    log.info(
        "macro.fetch_pkr_usd.success",
        pkr_per_usd=str(pkr_rate),
        rate_date=str(rate_date),
    )
    return MacroFxResult(pkr_per_usd=pkr_rate, rate_date=rate_date)
