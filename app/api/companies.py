import json
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.templates import templates
from app.schemas.company import (
    CompanyDetail,
    CompanyListItem,
    CompanySearchItem,
    PaginatedResponse,
)
from app.schemas.fundamental import FundamentalsResponse
from app.schemas.price import PriceHistoryResponse
from app.schemas.score import CompositeScoreResponse
from app.services import insights_service, report_service, watchlist_service
from app.services.drivers import coverage_stats, extract_drivers

router = APIRouter(prefix="/companies", tags=["companies"])
_log = structlog.get_logger(__name__)


def _is_browser_request(request: Request) -> bool:
    accept = request.headers.get("accept", "")
    # Browsers send Accept: text/html first; API clients send application/json
    return "text/html" in accept and "application/json" not in accept.split(",")[0]


@router.get("", response_model=PaginatedResponse[CompanyListItem])
async def list_companies(
    sector: str | None = Query(default=None, description="Filter by sector slug"),
    is_bank: bool | None = Query(default=None, description="Filter by bank flag"),
    search: str | None = Query(default=None, description="Search symbol or name"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_session),
) -> PaginatedResponse[CompanyListItem]:
    return await report_service.get_companies(
        db,
        sector=sector,
        is_bank=is_bank,
        search=search,
        limit=limit,
        offset=offset,
    )


@router.get("/search", response_model=list[CompanySearchItem])
async def search_companies(
    q: str = Query(min_length=1, max_length=60),
    limit: int = Query(default=8, ge=1, le=25),
    db: AsyncSession = Depends(get_session),
) -> list[CompanySearchItem]:
    """Lightweight symbol/name typeahead with latest signal attached."""
    return await report_service.search_companies(db, q=q, limit=limit)


# ── Annual fundamentals table spec (label, attr, format kind) ────────────────
# "kind" selects the Jinja filter; "trend" rows get YoY up/down coloring.
_ANNUAL_ROWS: list[dict[str, Any]] = [
    {"label": "Revenue", "attr": "revenue", "kind": "mn", "trend": True},
    {"label": "Net profit", "attr": "net_profit", "kind": "mn", "trend": True},
    {"label": "Net margin", "attr": "net_margin", "kind": "pct", "trend": True},
    {"label": "EPS", "attr": "eps", "kind": "rs", "trend": True},
    {"label": "DPS", "attr": "dps", "kind": "rs", "trend": False},
    {"label": "ROE", "attr": "roe", "kind": "pct", "trend": True},
    {"label": "ROA (derived)", "attr": "roa", "kind": "pct", "trend": True},
    {"label": "P/E", "attr": "pe_ratio", "kind": "ratio", "trend": False},
    {"label": "P/B", "attr": "pb_ratio", "kind": "ratio", "trend": False},
    {"label": "Dividend yield", "attr": "dividend_yield", "kind": "pct", "trend": False},
    {"label": "Debt / equity (LT, derived)", "attr": "debt_to_equity", "kind": "ratio", "trend": False},
    {"label": "Interest coverage (derived)", "attr": "interest_coverage", "kind": "ratio", "trend": False},
    {"label": "Book value / share", "attr": "book_value_per_share", "kind": "rs", "trend": False},
    {"label": "Total assets (fixed)", "attr": "total_assets", "kind": "mn", "trend": False},
    {"label": "Total equity", "attr": "total_equity", "kind": "mn", "trend": False},
    {"label": "Total liabilities (derived)", "attr": "total_liabilities", "kind": "mn", "trend": False},
    {"label": "Long-term debt", "attr": "long_term_debt", "kind": "mn", "trend": False},
    {"label": "Revenue growth YoY", "attr": "revenue_growth_yoy", "kind": "pct", "trend": True},
    {"label": "Earnings growth YoY", "attr": "earnings_growth_yoy", "kind": "pct", "trend": True},
]

_MAX_FUND_YEARS = 6


def _build_annual_table(fundamentals: FundamentalsResponse | None) -> dict[str, Any]:
    """Transpose annual fundamentals into row-per-metric with YoY trend flags.

    Values stay raw (Decimal); the template applies the unit filter chosen by
    each row's "kind". Trend is computed vs the previous fiscal year: 1 up,
    -1 down, 0 flat/unknown.
    """
    annual = list(fundamentals.annual) if fundamentals else []
    annual = annual[:_MAX_FUND_YEARS]  # already newest-first
    years = [a.fiscal_year for a in annual]

    rows: list[dict[str, Any]] = []
    for spec in _ANNUAL_ROWS:
        cells: list[dict[str, Any]] = []
        for i, a in enumerate(annual):
            value = getattr(a, spec["attr"], None)
            trend = 0
            if spec["trend"] and value is not None and i + 1 < len(annual):
                prev = getattr(annual[i + 1], spec["attr"], None)
                if prev is not None:
                    if value > prev:
                        trend = 1
                    elif value < prev:
                        trend = -1
            cells.append({"value": value, "trend": trend})
        if any(c["value"] is not None for c in cells):
            rows.append({"label": spec["label"], "kind": spec["kind"], "cells": cells})

    return {"years": years, "rows": rows}


async def _build_company_page_context(
    request: Request, symbol: str, db: AsyncSession
) -> dict[str, Any] | None:
    detail = await report_service.get_company_detail(symbol, db)
    if detail is None:
        return None

    scores = await report_service.get_company_scores(symbol, db, limit=90)
    latest_score = scores[0] if scores else None
    prices = await report_service.get_company_prices(symbol, db, days=365)
    fundamentals = await report_service.get_company_fundamentals(symbol, db)
    watched = symbol in await watchlist_service.watched_symbols(db)

    try:
        valuation = await insights_service.get_valuation_data(symbol, db)
    except Exception as exc:
        _log.warning("companies.valuation_failed", symbol=symbol, error=str(exc))
        valuation = None

    drivers = (
        extract_drivers(latest_score.pillar_coverage, is_bank=detail.is_bank, limit=3)
        if latest_score
        else {"positive": [], "negative": [], "missing": []}
    )
    coverage = coverage_stats(latest_score.pillar_coverage if latest_score else None)

    prices_json = "[]"
    if prices and prices.prices:
        prices_json = json.dumps(
            [
                {
                    "date": p.date.isoformat(),
                    "open": float(p.open) if p.open else None,
                    "high": float(p.high) if p.high else None,
                    "low": float(p.low) if p.low else None,
                    "close": float(p.close) if p.close else None,
                    "volume": int(p.volume) if p.volume else None,
                }
                for p in prices.prices
            ]
        )

    # Score history, ascending for the chart
    scores_json = json.dumps(
        [
            {
                "date": s.scored_at.date().isoformat(),
                "score": float(s.composite_score),
                "signal": s.signal,
            }
            for s in reversed(scores)
        ]
    )

    return {
        "active_page": None,
        "company": detail,
        "symbol": detail.symbol,
        "latest_score": latest_score,
        "drivers": drivers,
        "coverage": coverage,
        "fundamentals": fundamentals,
        "annual_table": _build_annual_table(fundamentals),
        "valuation": valuation,
        "watched": watched,
        "prices_json": prices_json,
        "scores_json": scores_json,
        "score_points": len(scores),
    }


@router.get("/{symbol}", response_model=None)
async def get_company(
    request: Request,
    symbol: str,
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse | CompanyDetail:
    sym = symbol.upper()

    if _is_browser_request(request):
        context = await _build_company_page_context(request, sym, db)
        if context is None:
            return templates.TemplateResponse(
                request=request,
                name="errors/404.html",
                context={"path": request.url.path},
                status_code=404,
            )
        _log.info("companies.get_company.html", symbol=sym)
        return templates.TemplateResponse(
            request=request,
            name="pages/company.html",
            context=context,
        )

    detail = await report_service.get_company_detail(sym, db)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Company '{symbol}' not found")
    return detail


@router.get("/{symbol}/scores", response_model=list[CompositeScoreResponse])
async def get_company_scores(
    symbol: str,
    limit: int = Query(default=10, ge=1, le=100),
    db: AsyncSession = Depends(get_session),
) -> list[CompositeScoreResponse]:
    detail = await report_service.get_company_detail(symbol.upper(), db)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Company '{symbol}' not found")
    return await report_service.get_company_scores(symbol.upper(), db, limit=limit)


@router.get("/{symbol}/prices", response_model=PriceHistoryResponse)
async def get_company_prices(
    symbol: str,
    days: int = Query(default=365, ge=1, le=1825),
    db: AsyncSession = Depends(get_session),
) -> PriceHistoryResponse:
    result = await report_service.get_company_prices(symbol.upper(), db, days=days)
    if result is None:
        raise HTTPException(status_code=404, detail=f"Company '{symbol}' not found")
    return result


@router.get("/{symbol}/fundamentals", response_model=FundamentalsResponse)
async def get_company_fundamentals(
    symbol: str,
    db: AsyncSession = Depends(get_session),
) -> FundamentalsResponse:
    result = await report_service.get_company_fundamentals(symbol.upper(), db)
    if result is None:
        raise HTTPException(status_code=404, detail=f"Company '{symbol}' not found")
    return result
