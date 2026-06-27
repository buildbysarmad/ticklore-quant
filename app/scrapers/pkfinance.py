"""Authenticated HTTP scraper for pkfinance.info fundamentals data."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, time as dtime, timezone
from pathlib import Path
from typing import Any

import httpx
import structlog

from app.core.config import settings
from app.parsers.pkfinance import parse_annual, parse_quarterly
from app.scrapers.exceptions import ScrapingAuthError, ScrapingBlockedError, ScrapingHTTPError

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    from backports.zoneinfo import ZoneInfo  # type: ignore[no-redef]

_PKT = ZoneInfo("Asia/Karachi")


class PkfinanceScraper:
    """Authenticated HTTP scraper for pkfinance.info.

    Responsibilities:
    - Session management (cookie load/save from ~/.ticklore-quant/)
    - Rate limiting (SCRAPER_RATE_LIMIT_SECONDS between requests)
    - PSX trading-hours guard (raises ScrapingBlockedError)
    - In-memory response cache (cache_key → parsed data)
    - HTML fetching and parsing delegation

    __init__ performs no network calls.
    """

    def __init__(self, session_file: Path | None = None) -> None:
        self._session_file: Path = session_file or (
            Path.home() / ".ticklore-quant" / "pkfinance_session.json"
        )
        self._cookies: dict[str, str] = {}
        # cache key → (parsed records, cached_at)
        self._cache: dict[str, tuple[list[dict[str, Any]], datetime]] = {}
        self._last_request_at: datetime | None = None
        self._log = structlog.get_logger(__name__)
        self._load_cookies()

    # ------------------------------------------------------------------
    # Cookie persistence — no network
    # ------------------------------------------------------------------

    def _load_cookies(self) -> None:
        """Load persisted session cookies from disk (no network call)."""
        if self._session_file.exists():
            try:
                raw = self._session_file.read_text(encoding="utf-8")
                self._cookies = json.loads(raw)
                self._log.debug(
                    "pkfinance.session.loaded", cookie_count=len(self._cookies)
                )
            except Exception as exc:
                self._log.warning("pkfinance.session.load_failed", error=str(exc))
                self._cookies = {}

    def _save_cookies(self, cookies: dict[str, str]) -> None:
        """Persist session cookies to disk."""
        self._session_file.parent.mkdir(parents=True, exist_ok=True)
        self._session_file.write_text(json.dumps(cookies), encoding="utf-8")
        self._cookies = cookies
        self._log.debug("pkfinance.session.saved", cookie_count=len(cookies))

    # ------------------------------------------------------------------
    # PSX trading-hours guard
    # ------------------------------------------------------------------

    def _current_pkt_time(self) -> dtime:
        """Return the current wall-clock time in PKT. Override in tests."""
        return datetime.now(_PKT).time()

    def _assert_outside_trading_hours(self) -> None:
        """Raise ScrapingBlockedError if the current PKT time falls inside trading hours."""
        now_pkt = self._current_pkt_time()
        start_h, start_m = (
            int(p) for p in settings.PSX_TRADING_HOURS_START.split(":")
        )
        end_h, end_m = (
            int(p) for p in settings.PSX_TRADING_HOURS_END.split(":")
        )
        block_start = dtime(start_h, start_m)
        block_end = dtime(end_h, end_m)
        if block_start <= now_pkt <= block_end:
            raise ScrapingBlockedError(
                f"Scraping blocked during PSX trading hours "
                f"({settings.PSX_TRADING_HOURS_START}–{settings.PSX_TRADING_HOURS_END} PKT). "
                f"Current PKT time: {now_pkt.strftime('%H:%M')}"
            )

    # ------------------------------------------------------------------
    # Rate limiting
    # ------------------------------------------------------------------

    async def _apply_rate_limit(self) -> None:
        """Enforce SCRAPER_RATE_LIMIT_SECONDS between consecutive HTTP requests."""
        if self._last_request_at is not None:
            elapsed = (
                datetime.now(timezone.utc) - self._last_request_at
            ).total_seconds()
            wait = settings.SCRAPER_RATE_LIMIT_SECONDS - elapsed
            if wait > 0:
                self._log.debug(
                    "pkfinance.rate_limit.waiting", seconds=round(wait, 2)
                )
                await asyncio.sleep(wait)
        self._last_request_at = datetime.now(timezone.utc)

    # ------------------------------------------------------------------
    # Low-level HTTP — separated for test mockability
    # ------------------------------------------------------------------

    async def _do_post(
        self, url: str, data: dict[str, str]
    ) -> httpx.Response:
        """POST request (no cookies). Separated so tests can monkeypatch it."""
        await self._apply_rate_limit()
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=httpx.Timeout(30.0),
        ) as client:
            return await client.post(url, data=data)

    async def _do_get(self, url: str) -> httpx.Response:
        """GET request with session cookies. Separated so tests can monkeypatch it."""
        await self._apply_rate_limit()
        async with httpx.AsyncClient(
            cookies=self._cookies,
            follow_redirects=True,
            timeout=httpx.Timeout(30.0),
        ) as client:
            return await client.get(url)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def login(self) -> None:
        """Authenticate with pkfinance.info and persist session cookies to disk.

        The PKFINANCE_PASSWORD is passed only in the POST body and is never logged.
        """
        self._log.info("pkfinance.login.start", email=settings.PKFINANCE_EMAIL)
        response = await self._do_post(
            f"{settings.PKFINANCE_BASE_URL}/login",
            data={
                "email": settings.PKFINANCE_EMAIL,
                "password": settings.PKFINANCE_PASSWORD,
            },
        )
        if response.status_code not in {200, 302}:
            self._log.error(
                "pkfinance.login.failed",
                status=response.status_code,
                email=settings.PKFINANCE_EMAIL,
            )
            raise ScrapingAuthError(
                f"Login failed with HTTP {response.status_code}"
            )
        self._save_cookies(dict(response.cookies))
        self._log.info("pkfinance.login.success", email=settings.PKFINANCE_EMAIL)

    async def fetch_annual(self, symbol: str) -> list[dict[str, Any]]:
        """Fetch and parse annual fundamentals for *symbol*.

        Returns cached parsed records if available (no HTTP call on repeat calls).
        Raises ScrapingBlockedError during PSX trading hours (09:30–15:30 PKT).
        Raises ScrapingHTTPError on non-200 responses.
        """
        self._assert_outside_trading_hours()

        cache_key = f"annual:{symbol.upper()}"
        if cache_key in self._cache:
            self._log.debug("pkfinance.fetch_annual.cache_hit", symbol=symbol)
            return self._cache[cache_key][0]

        url = f"{settings.PKFINANCE_BASE_URL}/kse/fundamentals/{symbol.upper()}"
        self._log.info("pkfinance.fetch_annual.fetching", symbol=symbol, url=url)
        response = await self._do_get(url)

        if response.status_code != 200:
            self._log.error(
                "pkfinance.fetch_annual.http_error",
                symbol=symbol,
                status=response.status_code,
            )
            raise ScrapingHTTPError(
                f"HTTP {response.status_code} fetching annual fundamentals for {symbol}"
            )

        parsed = parse_annual(response.text, symbol)
        self._cache[cache_key] = (parsed, datetime.now(timezone.utc))
        self._log.info(
            "pkfinance.fetch_annual.success",
            symbol=symbol,
            years=[r.get("fiscal_year") for r in parsed],
        )
        return parsed

    async def fetch_quarterly(self, symbol: str) -> list[dict[str, Any]]:
        """Fetch and parse quarterly fundamentals for *symbol*.

        Returns cached parsed records if available (no HTTP call on repeat calls).
        Raises ScrapingBlockedError during PSX trading hours (09:30–15:30 PKT).
        Raises ScrapingHTTPError on non-200 responses.
        """
        self._assert_outside_trading_hours()

        cache_key = f"quarterly:{symbol.upper()}"
        if cache_key in self._cache:
            self._log.debug("pkfinance.fetch_quarterly.cache_hit", symbol=symbol)
            return self._cache[cache_key][0]

        url = (
            f"{settings.PKFINANCE_BASE_URL}/kse/fundamentals_research/{symbol.upper()}"
        )
        self._log.info("pkfinance.fetch_quarterly.fetching", symbol=symbol, url=url)
        response = await self._do_get(url)

        if response.status_code != 200:
            self._log.error(
                "pkfinance.fetch_quarterly.http_error",
                symbol=symbol,
                status=response.status_code,
            )
            raise ScrapingHTTPError(
                f"HTTP {response.status_code} fetching quarterly fundamentals for {symbol}"
            )

        parsed = parse_quarterly(response.text, symbol)
        self._cache[cache_key] = (parsed, datetime.now(timezone.utc))
        self._log.info(
            "pkfinance.fetch_quarterly.success",
            symbol=symbol,
            quarters=len(parsed),
        )
        return parsed
