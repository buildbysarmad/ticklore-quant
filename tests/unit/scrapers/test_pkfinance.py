"""Unit tests for PkfinanceScraper (all HTTP mocked)."""

from __future__ import annotations

import json
from datetime import time
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.scrapers.exceptions import ScrapingAuthError, ScrapingBlockedError, ScrapingHTTPError
from app.scrapers.pkfinance import PkfinanceScraper


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def scraper(tmp_path: Path) -> PkfinanceScraper:
    """Fresh PkfinanceScraper with session file isolated to tmp_path."""
    return PkfinanceScraper(session_file=tmp_path / "pkfinance_session.json")


@pytest.fixture
def annual_fixture_html() -> str:
    path = (
        Path(__file__).parent.parent.parent
        / "fixtures"
        / "pkfinance_annual_ENGRO.html"
    )
    return path.read_text(encoding="utf-8")


def _ok_response(text: str = "<html/>", cookies: dict[str, str] | None = None) -> MagicMock:
    """Build a mock httpx.Response with status 200."""
    resp = MagicMock()
    resp.status_code = 200
    resp.text = text
    resp.cookies = cookies or {}
    return resp


# ---------------------------------------------------------------------------
# AC1 — Init without network calls
# ---------------------------------------------------------------------------


def test_init_makes_no_network_calls(tmp_path: Path) -> None:
    """PkfinanceScraper.__init__ must not perform any I/O beyond loading cookies."""
    scraper = PkfinanceScraper(session_file=tmp_path / "no_session.json")
    # If we reach here without network errors, init is clean.
    assert scraper._cookies == {}
    assert scraper._cache == {}
    assert scraper._last_request_at is None


def test_init_loads_existing_cookies(tmp_path: Path) -> None:
    """Cookies present on disk are loaded into memory at init (no network)."""
    session_file = tmp_path / "pkfinance_session.json"
    session_file.write_text(json.dumps({"session_id": "abc123"}), encoding="utf-8")
    s = PkfinanceScraper(session_file=session_file)
    assert s._cookies == {"session_id": "abc123"}


# ---------------------------------------------------------------------------
# AC2 — login() with mocked HTTP → cookies persisted to disk
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_login_persists_cookies(scraper: PkfinanceScraper, tmp_path: Path) -> None:
    mock_resp = _ok_response(cookies={"session_id": "tok123", "csrf": "csrfval"})

    async def mock_do_post(url: str, data: dict[str, str]) -> MagicMock:
        return mock_resp

    scraper._do_post = mock_do_post  # type: ignore[method-assign]
    await scraper.login()

    session_file = tmp_path / "pkfinance_session.json"
    assert session_file.exists(), "Session file must be written after login"
    saved = json.loads(session_file.read_text(encoding="utf-8"))
    assert saved["session_id"] == "tok123"
    assert saved["csrf"] == "csrfval"


@pytest.mark.asyncio
async def test_login_raises_auth_error_on_non_200(scraper: PkfinanceScraper) -> None:
    resp = MagicMock()
    resp.status_code = 401
    resp.cookies = {}

    async def mock_do_post(url: str, data: dict[str, str]) -> MagicMock:
        return resp

    scraper._do_post = mock_do_post  # type: ignore[method-assign]
    with pytest.raises(ScrapingAuthError, match="401"):
        await scraper.login()


@pytest.mark.asyncio
async def test_login_does_not_log_password(
    scraper: PkfinanceScraper, capfd: pytest.CaptureFixture[str]
) -> None:
    """Password must never appear in log output."""
    from app.core.config import settings

    posted_data: dict[str, str] = {}

    async def mock_do_post(url: str, data: dict[str, str]) -> MagicMock:
        posted_data.update(data)
        return _ok_response(cookies={"s": "1"})

    scraper._do_post = mock_do_post  # type: ignore[method-assign]
    await scraper.login()

    captured = capfd.readouterr()
    if settings.PKFINANCE_PASSWORD:
        assert settings.PKFINANCE_PASSWORD not in captured.out
        assert settings.PKFINANCE_PASSWORD not in captured.err


# ---------------------------------------------------------------------------
# AC3 — fetch_annual with mocked response → returns parsed dict
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_annual_returns_parsed_list(
    scraper: PkfinanceScraper, annual_fixture_html: str
) -> None:
    async def mock_do_get(url: str) -> MagicMock:
        return _ok_response(text=annual_fixture_html)

    scraper._do_get = mock_do_get  # type: ignore[method-assign]
    # Bypass trading hours check — assume it's outside hours for this test
    scraper._current_pkt_time = lambda: time(8, 0)  # type: ignore[method-assign]

    result = await scraper.fetch_annual("ENGRO")

    assert isinstance(result, list)
    assert len(result) >= 1
    first = result[0]
    assert first["fiscal_year"] == 2023
    assert first["revenue"] is not None


# ---------------------------------------------------------------------------
# AC4 — Second fetch_annual call hits cache, zero HTTP calls
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_annual_second_call_uses_cache(
    scraper: PkfinanceScraper, annual_fixture_html: str
) -> None:
    call_count = 0

    async def mock_do_get(url: str) -> MagicMock:
        nonlocal call_count
        call_count += 1
        return _ok_response(text=annual_fixture_html)

    scraper._do_get = mock_do_get  # type: ignore[method-assign]
    scraper._current_pkt_time = lambda: time(8, 0)  # type: ignore[method-assign]

    result1 = await scraper.fetch_annual("ENGRO")
    result2 = await scraper.fetch_annual("ENGRO")

    assert call_count == 1, "HTTP must only be called once; second call must hit cache"
    assert result1 == result2


# ---------------------------------------------------------------------------
# AC5 — Fetch during PSX trading hours → ScrapingBlockedError
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_annual_blocked_during_trading_hours(
    scraper: PkfinanceScraper,
) -> None:
    scraper._current_pkt_time = lambda: time(11, 0)  # type: ignore[method-assign]
    with pytest.raises(ScrapingBlockedError):
        await scraper.fetch_annual("ENGRO")


@pytest.mark.asyncio
async def test_fetch_quarterly_blocked_during_trading_hours(
    scraper: PkfinanceScraper,
) -> None:
    scraper._current_pkt_time = lambda: time(13, 30)  # type: ignore[method-assign]
    with pytest.raises(ScrapingBlockedError):
        await scraper.fetch_quarterly("ENGRO")


@pytest.mark.asyncio
async def test_fetch_outside_trading_hours_not_blocked(
    scraper: PkfinanceScraper, annual_fixture_html: str
) -> None:
    """Before 09:30 PKT should not raise ScrapingBlockedError."""
    scraper._current_pkt_time = lambda: time(8, 0)  # type: ignore[method-assign]

    async def mock_do_get(url: str) -> MagicMock:
        return _ok_response(text=annual_fixture_html)

    scraper._do_get = mock_do_get  # type: ignore[method-assign]
    result = await scraper.fetch_annual("ENGRO")
    assert isinstance(result, list)


# ---------------------------------------------------------------------------
# fetch_annual HTTP error path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_annual_raises_on_non_200(scraper: PkfinanceScraper) -> None:
    resp = MagicMock()
    resp.status_code = 403
    resp.text = "Forbidden"

    async def mock_do_get(url: str) -> MagicMock:
        return resp

    scraper._do_get = mock_do_get  # type: ignore[method-assign]
    scraper._current_pkt_time = lambda: time(8, 0)  # type: ignore[method-assign]

    with pytest.raises(ScrapingHTTPError, match="403"):
        await scraper.fetch_annual("ENGRO")


# ---------------------------------------------------------------------------
# Symbol normalisation (uppercase cache key)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_annual_symbol_case_normalised(
    scraper: PkfinanceScraper, annual_fixture_html: str
) -> None:
    call_count = 0

    async def mock_do_get(url: str) -> MagicMock:
        nonlocal call_count
        call_count += 1
        return _ok_response(text=annual_fixture_html)

    scraper._do_get = mock_do_get  # type: ignore[method-assign]
    scraper._current_pkt_time = lambda: time(8, 0)  # type: ignore[method-assign]

    await scraper.fetch_annual("engro")
    await scraper.fetch_annual("ENGRO")

    assert call_count == 1, "Lower- and upper-case symbols must share cache key"
