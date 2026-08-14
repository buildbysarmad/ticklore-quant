"""Authenticated HTTP scraper for pkfinance.info fundamentals data."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import structlog

from app.core.config import settings
from app.parsers.pkfinance import parse_annual, parse_quarterly
from app.scrapers.exceptions import ScrapingAuthError, ScrapingHTTPError

# Cache TTL defaults (seconds)
_ANNUAL_CACHE_TTL = timedelta(days=90)
_QUARTERLY_CACHE_TTL = timedelta(days=30)

# Retry defaults
_MAX_RETRIES = 3
_RETRY_BACKOFF_BASE = 2.0  # seconds — retries at 2s, 4s, 8s


class PkfinanceScraper:
    """Authenticated HTTP scraper for pkfinance.info.

    Responsibilities:
    - Session management (cookie load/save from ~/.ticklore-quant/)
    - Rate limiting (SCRAPER_RATE_LIMIT_SECONDS between requests)
    - In-memory response cache with TTL (cache_key → parsed data)
    - Automatic retry with exponential backoff on transient failures
    - Auto re-login on 401/403 responses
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
        self._logged_in = False
        self._load_cookies()

    # ------------------------------------------------------------------
    # Cookie persistence — no network
    # ------------------------------------------------------------------

    def _load_cookies(self) -> None:
        """Load persisted session cookies from disk (no network call)."""
        if self._session_file.exists():
            try:
                raw = self._session_file.read_text(encoding="utf-8")
                loaded = json.loads(raw)
                # Strip surrounding quotes that httpx may have preserved from Set-Cookie
                self._cookies = {k: v.strip('"') for k, v in loaded.items()}
                self._log.debug(
                    "pkfinance.session.loaded", cookie_count=len(self._cookies)
                )
            except Exception as exc:
                self._log.warning("pkfinance.session.load_failed", error=str(exc))
                self._cookies = {}

    def _save_cookies(self, cookies: dict[str, str]) -> None:
        """Persist session cookies to disk."""
        try:
            self._session_file.parent.mkdir(parents=True, exist_ok=True)
            self._session_file.write_text(json.dumps(cookies), encoding="utf-8")
            self._cookies = cookies
            self._log.debug("pkfinance.session.saved", cookie_count=len(cookies))
        except OSError as exc:
            self._log.error("pkfinance.session.save_failed", error=str(exc))
            self._cookies = cookies

    # ------------------------------------------------------------------
    # Cache with TTL
    # ------------------------------------------------------------------

    def _get_cached(self, cache_key: str, ttl: timedelta) -> list[dict[str, Any]] | None:
        """Return cached data if key exists and hasn't expired, else None."""
        entry = self._cache.get(cache_key)
        if entry is None:
            return None
        records, cached_at = entry
        if datetime.now(timezone.utc) - cached_at > ttl:
            self._log.debug("pkfinance.cache.expired", key=cache_key)
            del self._cache[cache_key]
            return None
        self._log.debug("pkfinance.cache.hit", key=cache_key)
        return records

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

    async def _do_get_anon(self, url: str) -> httpx.Response:
        """Unauthenticated GET (no session cookies). Used to fetch login page for CSRF."""
        await self._apply_rate_limit()
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=httpx.Timeout(30.0),
        ) as client:
            return await client.get(url)

    async def _do_post(
        self,
        url: str,
        data: dict[str, str],
        cookies: dict[str, str] | None = None,
    ) -> httpx.Response:
        """POST request. Separated so tests can monkeypatch it.

        follow_redirects=False so that a 302 login response exposes its
        Set-Cookie headers directly on the response object.
        cookies: optional pre-auth cookies (e.g. CSRF session from GET).
        """
        await self._apply_rate_limit()
        async with httpx.AsyncClient(
            cookies=cookies or {},
            follow_redirects=False,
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
    # Retry + auto re-login wrapper
    # ------------------------------------------------------------------

    async def _get_with_retry(self, url: str, *, context: str = "") -> httpx.Response:
        """GET with retry on transient errors and auto re-login on 401/403.

        Retries up to _MAX_RETRIES times with exponential backoff for:
        - httpx network errors (timeout, connection refused, etc.)
        - HTTP 5xx server errors
        On 401/403, attempts a single re-login before retrying.
        """
        last_exc: Exception | None = None

        for attempt in range(1, _MAX_RETRIES + 1):
            try:
                response = await self._do_get(url)

                # Auth expired — try re-login once
                if response.status_code in {401, 403}:
                    self._log.warning(
                        "pkfinance.auth_expired",
                        status=response.status_code,
                        attempt=attempt,
                        context=context,
                    )
                    if attempt == 1:
                        await self.login()
                        continue
                    raise ScrapingAuthError(
                        f"HTTP {response.status_code} after re-login — credentials may be invalid"
                    )

                # Server error — retry with backoff
                if response.status_code >= 500:
                    self._log.warning(
                        "pkfinance.server_error",
                        status=response.status_code,
                        attempt=attempt,
                        context=context,
                    )
                    if attempt < _MAX_RETRIES:
                        await asyncio.sleep(_RETRY_BACKOFF_BASE ** attempt)
                        continue
                    raise ScrapingHTTPError(
                        f"HTTP {response.status_code} after {_MAX_RETRIES} retries for {context}"
                    )

                return response

            except (httpx.TimeoutException, httpx.ConnectError, httpx.ReadError) as exc:
                last_exc = exc
                self._log.warning(
                    "pkfinance.network_error",
                    error=str(exc),
                    attempt=attempt,
                    context=context,
                )
                if attempt < _MAX_RETRIES:
                    await asyncio.sleep(_RETRY_BACKOFF_BASE ** attempt)
                    continue

        raise ScrapingHTTPError(
            f"Failed after {_MAX_RETRIES} retries for {context}: {last_exc}"
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def login(self) -> None:
        """Authenticate with pkfinance.info and persist session cookies to disk.

        pkfinance.info runs Zope/CookieCrumbler which uses __ac_name / __ac_password
        field names and returns a 302 redirect with session cookies on success.
        No CSRF token or pre-auth GET is required.

        The PKFINANCE_PASSWORD is passed only in the POST body and is never logged.
        Delegates to self._do_post so tests can monkeypatch.
        """
        login_url = f"{settings.PKFINANCE_BASE_URL}/loginPage"
        self._log.info("pkfinance.login.start", email=settings.PKFINANCE_EMAIL)

        # Zope CookieCrumbler uses __ac_name / __ac_password — not email/password.
        post_data: dict[str, str] = {
            "__ac_name": settings.PKFINANCE_EMAIL,
            "__ac_password": settings.PKFINANCE_PASSWORD,
        }

        # Retry the login POST on transient network errors (DNS resolution
        # failures, timeouts, connection resets). A single flaky-DNS glitch at
        # auth time must not abort the whole pipeline — mirror the GET retry path.
        last_exc: Exception | None = None
        response: httpx.Response | None = None
        for attempt in range(1, _MAX_RETRIES + 1):
            try:
                response = await self._do_post(login_url, data=post_data)
                break
            except (
                httpx.TimeoutException,
                httpx.ConnectError,
                httpx.ReadError,
            ) as exc:
                last_exc = exc
                self._log.warning(
                    "pkfinance.login.network_error",
                    error=str(exc),
                    attempt=attempt,
                )
                if attempt < _MAX_RETRIES:
                    await asyncio.sleep(_RETRY_BACKOFF_BASE ** attempt)
                    continue

        if response is None:
            raise ScrapingHTTPError(
                f"Login failed after {_MAX_RETRIES} retries (network error): {last_exc}"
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

        # Cookies land on the 302 response (follow_redirects=False).
        # httpx preserves surrounding quotes from Set-Cookie values (e.g. __inx="abc")
        # as part of the Python string. Strip them so they don't get double-quoted
        # when passed back to a new httpx.AsyncClient(cookies=...).
        cookies: dict[str, str] = {}
        for r in response.history:
            for k, v in r.cookies.items():
                cookies[k] = v.strip('"')
        for k, v in response.cookies.items():
            cookies[k] = v.strip('"')
        self._log.debug("pkfinance.login.cookies", count=len(cookies))
        if not cookies:
            raise ScrapingAuthError(
                "Login returned no session cookies — check credentials or pkfinance.info auth flow"
            )
        self._save_cookies(cookies)
        self._logged_in = True
        self._log.info("pkfinance.login.success", email=settings.PKFINANCE_EMAIL)

    async def fetch_annual(self, symbol: str) -> list[dict[str, Any]]:
        """Fetch and parse annual fundamentals for *symbol*.

        Returns cached parsed records if available and not expired (90-day TTL).
        Raises ScrapingHTTPError on non-200 responses after retries.
        Auto re-logins on 401/403.
        """
        cache_key = f"annual:{symbol.upper()}"
        cached = self._get_cached(cache_key, _ANNUAL_CACHE_TTL)
        if cached is not None:
            return cached

        url = f"{settings.PKFINANCE_BASE_URL}/kse/fundamentals/{symbol.upper()}"
        self._log.info("pkfinance.fetch_annual.fetching", symbol=symbol, url=url)
        response = await self._get_with_retry(url, context=f"annual/{symbol}")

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

        # pkfinance.info returns HTTP 200 with a login page (not 401/403)
        # when session cookies are invalid/expired. Detect and re-login once.
        if not parsed and ("loginPage" in response.text or "__ac_name" in response.text):
            self._log.warning(
                "pkfinance.fetch_annual.login_page_detected",
                symbol=symbol,
                html_length=len(response.text),
            )
            await self.login()
            response = await self._get_with_retry(url, context=f"annual/{symbol} (after re-login)")
            if response.status_code == 200:
                parsed = parse_annual(response.text, symbol)
            if not parsed:
                self._log.error(
                    "pkfinance.fetch_annual.still_empty_after_relogin",
                    symbol=symbol,
                )
                # Do not cache auth failures — empty would poison the 90-day TTL.
                return parsed

        # Only cache successful parses. Empty (ETFs/rights with no table) must not
        # block a later retry for 90 days after a transient parse/auth glitch.
        if parsed:
            self._cache[cache_key] = (parsed, datetime.now(timezone.utc))
        self._log.info(
            "pkfinance.fetch_annual.success",
            symbol=symbol,
            years=[r.get("fiscal_year") for r in parsed],
        )
        return parsed

    async def fetch_quarterly(self, symbol: str) -> list[dict[str, Any]]:
        """Fetch and parse quarterly fundamentals for *symbol*.

        Returns cached parsed records if available and not expired (30-day TTL).
        Raises ScrapingHTTPError on non-200 responses after retries.
        Auto re-logins on 401/403.
        """
        cache_key = f"quarterly:{symbol.upper()}"
        cached = self._get_cached(cache_key, _QUARTERLY_CACHE_TTL)
        if cached is not None:
            return cached

        url = (
            f"{settings.PKFINANCE_BASE_URL}/kse/fundamentals_research/{symbol.upper()}"
        )
        self._log.info("pkfinance.fetch_quarterly.fetching", symbol=symbol, url=url)
        response = await self._get_with_retry(url, context=f"quarterly/{symbol}")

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

        # Detect login page returned as 200 (same issue as fetch_annual)
        if not parsed and ("loginPage" in response.text or "__ac_name" in response.text):
            self._log.warning(
                "pkfinance.fetch_quarterly.login_page_detected",
                symbol=symbol,
            )
            await self.login()
            response = await self._get_with_retry(url, context=f"quarterly/{symbol} (after re-login)")
            if response.status_code == 200:
                parsed = parse_quarterly(response.text, symbol)
            if not parsed:
                return parsed

        if parsed:
            self._cache[cache_key] = (parsed, datetime.now(timezone.utc))
        self._log.info(
            "pkfinance.fetch_quarterly.success",
            symbol=symbol,
            quarters=len(parsed),
        )
        return parsed
