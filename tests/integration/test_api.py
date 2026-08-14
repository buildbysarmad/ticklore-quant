"""Integration tests for Phase 10 FastAPI routes.

Service layer functions are mocked so these tests pass without a live database,
while exercising the full HTTP layer: routing, query params, response serialization.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from app.schemas.company import (
    CompanyDetail,
    CompanyListItem,
    CompositeScoreSummary,
    PaginatedResponse,
)
from app.schemas.fundamental import FundamentalsResponse
from app.schemas.price import PriceHistoryResponse
from app.schemas.score import CompositeScoreResponse, ScreenerRow, ScoringRunSummary

_NOW = datetime(2026, 6, 29, 0, 0, 0, tzinfo=timezone.utc)
_SCORE = Decimal("75.50")
_CLOSE = Decimal("100.00")


# ── Helpers ────────────────────────────────────────────────────────────────────

def _screener_row(signal: str = "BUY") -> ScreenerRow:
    return ScreenerRow(
        symbol="TEST",
        name="Test Company",
        sector="Technology",
        signal=signal,
        signal_strength="STRONG",
        composite_score=_SCORE,
        universe_rank=1,
        sector_rank=1,
        latest_close=_CLOSE,
        scored_at=_NOW,
    )


def _paginated_screener(
    signal: str = "BUY",
    total: int = 1,
    limit: int = 50,
    offset: int = 0,
) -> PaginatedResponse[ScreenerRow]:
    items = [_screener_row(signal)] if total > 0 else []
    return PaginatedResponse[ScreenerRow](
        total=total, limit=limit, offset=offset, items=items
    )


def _company_detail() -> CompanyDetail:
    return CompanyDetail(
        symbol="TEST",
        name="Test Company",
        sector_name="Technology",
        is_bank=False,
        is_active=True,
        listed_on=None,
        shares_outstanding=None,
        latest_score=CompositeScoreSummary(
            composite_score=_SCORE,
            signal="BUY",
            signal_strength="STRONG",
            universe_rank=1,
            sector_rank=1,
            scored_at=_NOW,
        ),
        latest_close=_CLOSE,
    )


def _summary() -> ScoringRunSummary:
    return ScoringRunSummary(
        total_scored=90,
        buy_count=30,
        hold_count=40,
        sell_count=20,
        last_scored_at=_NOW,
        macro_sbp_rate=Decimal("22.0000"),
    )


# ── Health ─────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_health_includes_scored_companies(client: AsyncClient) -> None:
    with patch(
        "app.services.report_service.get_scored_companies_count",
        new_callable=AsyncMock,
        return_value=42,
    ):
        response = await client.get("/analyzer/health")
    assert response.status_code == 200
    data = response.json()
    assert "scored_companies" in data
    assert isinstance(data["scored_companies"], int)
    assert "version" in data


# ── Companies ──────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_list_companies_returns_paginated(client: AsyncClient) -> None:
    mock_result = PaginatedResponse[CompanyListItem](
        total=1,
        limit=50,
        offset=0,
        items=[
            CompanyListItem(
                symbol="TEST",
                name="Test Company",
                sector_name=None,
                is_bank=False,
                is_active=True,
            )
        ],
    )
    with patch(
        "app.services.report_service.get_companies",
        new_callable=AsyncMock,
        return_value=mock_result,
    ):
        response = await client.get("/analyzer/companies")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert len(data["items"]) == 1
    assert data["items"][0]["symbol"] == "TEST"


@pytest.mark.asyncio
async def test_get_company_invalid_returns_404(client: AsyncClient) -> None:
    with patch(
        "app.services.report_service.get_company_detail",
        new_callable=AsyncMock,
        return_value=None,
    ):
        response = await client.get("/analyzer/companies/INVALID")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_get_company_detail_found(client: AsyncClient) -> None:
    detail = _company_detail()
    with patch(
        "app.services.report_service.get_company_detail",
        new_callable=AsyncMock,
        return_value=detail,
    ):
        response = await client.get("/analyzer/companies/TEST")
    assert response.status_code == 200
    data = response.json()
    assert data["symbol"] == "TEST"
    assert data["latest_score"]["signal"] == "BUY"
    assert data["latest_score"]["composite_score"] == "75.50"


@pytest.mark.asyncio
async def test_get_company_scores(client: AsyncClient) -> None:
    scores = [
        CompositeScoreResponse(
            scored_at=_NOW,
            fiscal_year=2024,
            composite_score=_SCORE,
            signal="BUY",
            signal_strength="STRONG",
            universe_rank=1,
            sector_rank=1,
        )
    ]
    detail = _company_detail()
    with (
        patch(
            "app.services.report_service.get_company_detail",
            new_callable=AsyncMock,
            return_value=detail,
        ),
        patch(
            "app.services.report_service.get_company_scores",
            new_callable=AsyncMock,
            return_value=scores,
        ),
    ):
        response = await client.get("/analyzer/companies/TEST/scores")
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)
    assert data[0]["signal"] == "BUY"
    assert data[0]["fiscal_year"] == 2024


@pytest.mark.asyncio
async def test_get_company_scores_invalid_returns_404(client: AsyncClient) -> None:
    with patch(
        "app.services.report_service.get_company_detail",
        new_callable=AsyncMock,
        return_value=None,
    ):
        response = await client.get("/analyzer/companies/INVALID/scores")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_get_company_prices(client: AsyncClient) -> None:
    prices = PriceHistoryResponse(symbol="TEST", prices=[])
    with patch(
        "app.services.report_service.get_company_prices",
        new_callable=AsyncMock,
        return_value=prices,
    ):
        response = await client.get("/analyzer/companies/TEST/prices?days=365")
    assert response.status_code == 200
    data = response.json()
    assert data["symbol"] == "TEST"
    assert isinstance(data["prices"], list)


@pytest.mark.asyncio
async def test_get_company_prices_invalid_returns_404(client: AsyncClient) -> None:
    with patch(
        "app.services.report_service.get_company_prices",
        new_callable=AsyncMock,
        return_value=None,
    ):
        response = await client.get("/analyzer/companies/INVALID/prices")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_get_company_fundamentals(client: AsyncClient) -> None:
    fundamentals = FundamentalsResponse(symbol="TEST", annual=[], quarterly=[])
    with patch(
        "app.services.report_service.get_company_fundamentals",
        new_callable=AsyncMock,
        return_value=fundamentals,
    ):
        response = await client.get("/analyzer/companies/TEST/fundamentals")
    assert response.status_code == 200
    data = response.json()
    assert data["symbol"] == "TEST"
    assert isinstance(data["annual"], list)
    assert isinstance(data["quarterly"], list)


@pytest.mark.asyncio
async def test_get_company_fundamentals_invalid_returns_404(client: AsyncClient) -> None:
    with patch(
        "app.services.report_service.get_company_fundamentals",
        new_callable=AsyncMock,
        return_value=None,
    ):
        response = await client.get("/analyzer/companies/INVALID/fundamentals")
    assert response.status_code == 404


# ── Screener ───────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_screener_buy_signal_only(client: AsyncClient) -> None:
    mock_result = _paginated_screener("BUY")
    with patch(
        "app.services.report_service.get_screener",
        new_callable=AsyncMock,
        return_value=mock_result,
    ):
        response = await client.get("/analyzer/screener?signal=BUY")
    assert response.status_code == 200
    data = response.json()
    assert all(item["signal"] == "BUY" for item in data["items"])


@pytest.mark.asyncio
async def test_screener_pagination(client: AsyncClient) -> None:
    mock_result = PaginatedResponse[ScreenerRow](
        total=20, limit=10, offset=10, items=[]
    )
    with patch(
        "app.services.report_service.get_screener",
        new_callable=AsyncMock,
        return_value=mock_result,
    ):
        response = await client.get("/analyzer/screener?limit=10&offset=10")
    assert response.status_code == 200
    data = response.json()
    assert data["limit"] == 10
    assert data["offset"] == 10
    assert data["total"] == 20


@pytest.mark.asyncio
async def test_screener_invalid_signal_rejected(client: AsyncClient) -> None:
    response = await client.get("/analyzer/screener?signal=INVALID")
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_screener_limit_max_enforced(client: AsyncClient) -> None:
    response = await client.get("/analyzer/screener?limit=999")
    assert response.status_code == 422


# ── Scores ─────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_latest_scoring_summary(client: AsyncClient) -> None:
    summary = _summary()
    with patch(
        "app.services.report_service.get_scoring_run_summary",
        new_callable=AsyncMock,
        return_value=summary,
    ):
        response = await client.get("/analyzer/scores/latest")
    assert response.status_code == 200
    data = response.json()
    assert data["total_scored"] == 90
    assert data["buy_count"] == 30
    assert data["hold_count"] == 40
    assert data["sell_count"] == 20


@pytest.mark.asyncio
async def test_trigger_rescore_returns_immediately(client: AsyncClient) -> None:
    async def _noop() -> None:
        pass

    with patch("app.api.scores._run_scoring_background", new=_noop):
        response = await client.post("/analyzer/scores/trigger")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "triggered"
    assert "job_id" in data
    assert len(data["job_id"]) == 36  # UUID4 format


# ── HTMX Partials ──────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_screener_table_partial_returns_html(client: AsyncClient) -> None:
    mock_result = _paginated_screener("BUY")
    with patch(
        "app.services.report_service.get_screener",
        new_callable=AsyncMock,
        return_value=mock_result,
    ):
        response = await client.get("/analyzer/partials/screener-table")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "TEST" in response.text


@pytest.mark.asyncio
async def test_market_strip_partial_returns_html(client: AsyncClient) -> None:
    summary = _summary()
    with patch(
        "app.services.report_service.get_scoring_run_summary",
        new_callable=AsyncMock,
        return_value=summary,
    ):
        response = await client.get("/analyzer/partials/market-strip")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "BUY" in response.text


@pytest.mark.asyncio
async def test_screener_why_partial_returns_html(client: AsyncClient) -> None:
    detail = _company_detail()
    scores = [
        CompositeScoreResponse(
            scored_at=_NOW,
            fiscal_year=2024,
            composite_score=_SCORE,
            signal="BUY",
            signal_strength="STRONG",
            universe_rank=1,
            sector_rank=1,
            confidence="HIGH",
            pillar_coverage={
                "quality": {"metrics": {"roe": 90.0, "roa": 70.0}},
                "valuation": {"metrics": {"pe_ratio": 80.0}},
            },
        )
    ]
    with (
        patch(
            "app.services.report_service.get_company_detail",
            new_callable=AsyncMock,
            return_value=detail,
        ),
        patch(
            "app.services.report_service.get_company_scores",
            new_callable=AsyncMock,
            return_value=scores,
        ),
    ):
        response = await client.get("/analyzer/partials/screener-why/TEST")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "TEST" in response.text


@pytest.mark.asyncio
async def test_company_search_returns_results(client: AsyncClient) -> None:
    from app.schemas.company import CompanySearchItem

    items = [
        CompanySearchItem(
            symbol="TEST",
            name="Test Company",
            sector_name="Technology",
            is_bank=False,
            signal="BUY",
            composite_score=_SCORE,
        )
    ]
    with patch(
        "app.services.report_service.search_companies",
        new_callable=AsyncMock,
        return_value=items,
    ):
        response = await client.get("/analyzer/companies/search?q=TE")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1
    assert data[0]["symbol"] == "TEST"


@pytest.mark.asyncio
async def test_changes_endpoint(client: AsyncClient) -> None:
    from app.schemas.score import ChangesResponse

    empty = ChangesResponse(
        latest_run_at=_NOW,
        previous_run_at=None,
        signal_flips=[],
        top_movers=[],
    )
    with patch(
        "app.services.report_service.get_score_changes",
        new_callable=AsyncMock,
        return_value=empty,
    ):
        response = await client.get("/analyzer/changes")
    assert response.status_code == 200
    data = response.json()
    assert "signal_flips" in data
    assert "top_movers" in data


@pytest.mark.asyncio
async def test_watchlist_list_json(client: AsyncClient) -> None:
    with patch(
        "app.services.watchlist_service.list_watchlist",
        new_callable=AsyncMock,
        return_value=[],
    ):
        response = await client.get(
            "/analyzer/watchlist",
            headers={"Accept": "application/json"},
        )
    assert response.status_code == 200
    assert response.json() == []
