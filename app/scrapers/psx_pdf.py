"""PSX PDF discovery: scrapes dps.psx.com.pk company pages for bank annual report PDFs."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime

import httpx
import structlog

from app.core.constants import PSX_DPS_BASE_URL

_log = structlog.get_logger(__name__)

_PSX_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; ticklore-quant/1.0)",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": f"{PSX_DPS_BASE_URL}/",
}

# Keywords that identify an annual report announcement (case-insensitive)
_ANNUAL_REPORT_KEYWORDS: tuple[str, ...] = ("annual report", "annual accounts")
_EXCLUDE_TITLE_KEYWORDS: tuple[str, ...] = ("quarterly", "q1 ", "q2 ", "q3 ", "q4 ")


@dataclass(frozen=True)
class PdfListing:
    """A single annual report PDF discovered from PSX announcements."""

    symbol: str
    fiscal_year: int
    pdf_url: str
    announced_date: date


def _abs_pdf_url(href: str) -> str:
    if href.startswith("http://") or href.startswith("https://"):
        return href
    if href.startswith("/"):
        return f"{PSX_DPS_BASE_URL}{href}"
    return f"{PSX_DPS_BASE_URL}/{href}"


def _parse_announced_date(raw: str) -> date | None:
    raw = raw.strip()
    if not raw:
        return None
    for fmt in ("%b %d, %Y", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw[:19] if "T" in raw else raw, fmt).date()
        except (ValueError, TypeError):
            continue
    return None


def _title_is_annual_report(title: str) -> bool:
    lower = title.lower()
    if not any(kw in lower for kw in _ANNUAL_REPORT_KEYWORDS):
        return False
    return not any(kw in lower for kw in _EXCLUDE_TITLE_KEYWORDS)


def _infer_fiscal_year(title: str, announced_date: date) -> int:
    """Infer fiscal year from title text, else announced_date.year - 1."""
    year_ended = re.search(
        r"year\s+ended\s+(?:\w+\s+\d{1,2},?\s+)?(20\d{2})",
        title,
        flags=re.IGNORECASE,
    )
    if year_ended:
        return int(year_ended.group(1))

    match = re.search(r"\b(20\d{2})\b", title)
    if match:
        return int(match.group(1))

    return announced_date.year - 1


def _parse_company_page(html: str, symbol: str) -> list[PdfListing]:
    """Parse PSX company page HTML for annual-report PDF attachments."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    listings: list[PdfListing] = []

    for table in soup.find_all("table"):
        for tr in table.find_all("tr"):
            cells = tr.find_all("td")
            if len(cells) < 2:
                continue

            announced_date = _parse_announced_date(cells[0].get_text(" ", strip=True))
            title = cells[1].get_text(" ", strip=True)
            if not title or not _title_is_annual_report(title):
                continue

            pdf_link = None
            for anchor in tr.find_all("a", href=True):
                href = anchor["href"]
                if isinstance(href, str) and href.lower().endswith(".pdf"):
                    pdf_link = _abs_pdf_url(href)
                    break
            if not pdf_link:
                continue

            if announced_date is None:
                _log.warning(
                    "psx_pdf.parse_company_page.bad_date",
                    symbol=symbol,
                    title=title,
                )
                continue

            listings.append(
                PdfListing(
                    symbol=symbol,
                    fiscal_year=_infer_fiscal_year(title, announced_date),
                    pdf_url=pdf_link,
                    announced_date=announced_date,
                )
            )

    by_fy: dict[int, PdfListing] = {}
    for listing in listings:
        prev = by_fy.get(listing.fiscal_year)
        if prev is None or listing.announced_date > prev.announced_date:
            by_fy[listing.fiscal_year] = listing

    return list(by_fy.values())


def _parse_announcements(payload: list[dict], symbol: str) -> list[PdfListing]:
    """Parse legacy JSON announcements payloads (used in unit tests)."""
    listings: list[PdfListing] = []

    for item in payload:
        title: str = item.get("title", "") or ""
        if not _title_is_annual_report(title):
            continue

        pdf_url: str | None = (
            item.get("attachment") or item.get("pdf_url") or item.get("url")
        )
        if not pdf_url or not isinstance(pdf_url, str):
            continue

        raw_date: str = item.get("date", "") or item.get("announced_at", "") or ""
        announced_date = _parse_announced_date(raw_date)
        if announced_date is None:
            _log.warning(
                "psx_pdf.parse_announcements.bad_date",
                symbol=symbol,
                raw_date=raw_date,
                title=title,
            )
            continue

        listings.append(
            PdfListing(
                symbol=symbol,
                fiscal_year=_infer_fiscal_year(title, announced_date),
                pdf_url=pdf_url,
                announced_date=announced_date,
            )
        )

    return listings


async def discover_bank_pdfs(
    symbol: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> list[PdfListing]:
    """Discover annual report PDFs for *symbol* from the PSX company page.

    PSX no longer serves a JSON announcements API; we parse the embedded
    announcement tables on ``/company/{symbol}`` instead.
    """
    sym = symbol.strip().upper()
    url = f"{PSX_DPS_BASE_URL}/company/{sym}"
    log = _log.bind(symbol=sym, url=url)
    log.info("psx_pdf.discover.start")

    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient(
            follow_redirects=True,
            timeout=httpx.Timeout(30.0),
            headers=_PSX_HEADERS,
        )

    try:
        response = await client.get(url, headers=_PSX_HEADERS)
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        log.error(
            "psx_pdf.discover.http_error",
            status=exc.response.status_code,
            error=str(exc),
        )
        raise
    except httpx.RequestError as exc:
        log.error("psx_pdf.discover.request_error", error=str(exc))
        raise
    finally:
        if owns_client:
            await client.aclose()

    listings = _parse_company_page(response.text, sym)
    listings.sort(key=lambda x: x.fiscal_year, reverse=True)

    log.info("psx_pdf.discover.complete", symbol=sym, found=len(listings))
    return listings
