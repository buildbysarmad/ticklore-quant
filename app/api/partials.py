import structlog
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.insights import LAYMAN_TRANSLATIONS
from app.core.db import get_session
from app.core.templates import templates
from app.models.company import Company
from app.services import insights_service, report_service, watchlist_service
from app.services.swing_screener_service import run_swing_screener

router = APIRouter(prefix="/partials", tags=["partials"])
_log = structlog.get_logger(__name__)


def _error_html(request: Request, message: str) -> HTMLResponse:
    """Return a styled error partial that HTMX can swap in cleanly."""
    return templates.TemplateResponse(
        request=request,
        name="partials/error.html",
        context={"message": message},
        status_code=500,
    )


@router.get("/screener-table", response_class=HTMLResponse)
async def screener_table_partial(
    request: Request,
    signal: str | None = Query(default=None),
    sector: str | None = Query(default=None),
    is_bank: bool | None = Query(default=None),
    min_score: float | None = Query(default=None, ge=0.0, le=100.0),
    sort_by: str = Query(default="composite_score", pattern="^(composite_score|universe_rank|symbol)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    try:
        if signal == "":
            signal = None
        result = await report_service.get_screener(
            db,
            signal=signal,
            sector=sector or None,
            is_bank=is_bank,
            min_score=min_score,
            sort_by=sort_by,
            limit=limit,
            offset=offset,
        )
        return templates.TemplateResponse(
            request=request,
            name="partials/screener_rows.html",
            context={
                "rows": result.items,
                "total": result.total,
                "limit": result.limit,
                "offset": result.offset,
            },
        )
    except Exception as exc:
        _log.error("partials.screener_table.error", error=str(exc))
        return _error_html(request, "Failed to load screener data.")


@router.get("/swing-screener-table", response_class=HTMLResponse)
async def swing_screener_table_partial(
    request: Request,
    min_avg_traded_value: float | None = Query(default=None),
    min_avg_volume: int | None = Query(default=None),
    atr_pct_min: float | None = Query(default=None),
    atr_pct_max: float | None = Query(default=None),
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    try:
        overrides: dict[str, float | int] = {}
        if min_avg_traded_value is not None:
            overrides["min_avg_traded_value"] = min_avg_traded_value
        if min_avg_volume is not None:
            overrides["min_avg_volume"] = min_avg_volume
        if atr_pct_min is not None:
            overrides["atr_pct_min"] = atr_pct_min
        if atr_pct_max is not None:
            overrides["atr_pct_max"] = atr_pct_max

        result = await run_swing_screener(db, overrides=overrides or None)

        symbols = [c.symbol for c in result.candidates]
        name_map: dict[str, str] = {}
        if symbols:
            name_rows = await db.execute(
                select(Company.symbol, Company.name).where(Company.symbol.in_(symbols))
            )
            name_map = {sym: name for sym, name in name_rows.all()}

        candidates = [
            {
                "symbol": c.symbol,
                "name": name_map.get(c.symbol),
                "lenses": c.lenses,
                "atr_pct": c.atr_pct,
                "avg_volume": c.avg_volume,
                "avg_traded_value": c.avg_traded_value,
            }
            for c in result.candidates
        ]

        return templates.TemplateResponse(
            request=request,
            name="partials/swing_screener_rows.html",
            context={
                "candidates": candidates,
                "total_universe": result.total_universe,
                "total_passed_liquidity_gate": result.total_passed_liquidity_gate,
                "total_passed_volatility_gate": result.total_passed_volatility_gate,
                "benchmark_available": result.benchmark_available,
                "generated_at": result.generated_at,
            },
        )
    except Exception as exc:
        _log.error("partials.swing_screener_table.error", error=str(exc))
        return _error_html(request, "Failed to run swing screener.")


@router.get("/screener-why/{symbol}", response_class=HTMLResponse)
async def screener_why_partial(
    request: Request,
    symbol: str,
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    """Expandable 'why this score' row: pillar meters, drivers, missing metrics."""
    from app.services.drivers import coverage_stats, extract_drivers

    try:
        sym = symbol.upper()
        detail = await report_service.get_company_detail(sym, db)
        scores = await report_service.get_company_scores(sym, db, limit=1)
        latest = scores[0] if scores else None
        is_bank = detail.is_bank if detail else False

        drivers = (
            extract_drivers(latest.pillar_coverage, is_bank=is_bank, limit=3)
            if latest
            else {"positive": [], "negative": [], "missing": []}
        )
        coverage = coverage_stats(latest.pillar_coverage if latest else None)

        return templates.TemplateResponse(
            request=request,
            name="partials/screener_why.html",
            context={
                "symbol": sym,
                "is_bank": is_bank,
                "latest": latest,
                "drivers": drivers,
                "coverage": coverage,
            },
        )
    except Exception as exc:
        _log.error("partials.screener_why.error", symbol=symbol, error=str(exc))
        return _error_html(request, f"Failed to load score breakdown for {symbol.upper()}.")


@router.get("/market-strip", response_class=HTMLResponse)
async def market_strip_partial(
    request: Request,
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    """Global market context strip: signal counts, macro rates, data freshness."""
    try:
        from datetime import date

        summary = await report_service.get_scoring_run_summary(db)
        return templates.TemplateResponse(
            request=request,
            name="partials/market_strip.html",
            context={"summary": summary, "now_date": date.today()},
        )
    except Exception as exc:
        _log.error("partials.market_strip.error", error=str(exc))
        return _error_html(request, "Failed to load market context.")


@router.get("/search", response_class=HTMLResponse)
async def search_partial(
    request: Request,
    q: str = Query(default=""),
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    """Global typeahead dropdown."""
    try:
        query = q.strip()
        results = (
            await report_service.search_companies(db, q=query, limit=8) if query else []
        )
        return templates.TemplateResponse(
            request=request,
            name="partials/search_results.html",
            context={"results": results, "query": query},
        )
    except Exception as exc:
        _log.error("partials.search.error", error=str(exc))
        return _error_html(request, "Search failed.")


@router.get("/compare-panel", response_class=HTMLResponse)
async def compare_panel_partial(
    request: Request,
    sym_a: str | None = Query(default=None),
    sym_b: str | None = Query(default=None),
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    try:
        context = await _build_compare_context(sym_a, sym_b, db)
        _log.info("partials.compare_panel", sym_a=sym_a, sym_b=sym_b)
        return templates.TemplateResponse(
            request=request,
            name="partials/compare_panel.html",
            context=context,
        )
    except Exception as exc:
        _log.error("partials.compare_panel.error", error=str(exc))
        return _error_html(request, "Failed to load comparison data.")


def _is_listed_detail(detail) -> bool:
    return bool(
        detail
        and detail.is_active
        and getattr(detail, "listing_status", "NORMAL") == "NORMAL"
    )


async def _build_compare_context(
    sym_a: str | None, sym_b: str | None, db: AsyncSession
) -> dict:
    """Shared context builder for the compare page and its HTMX partial.

    Only actively listed companies are comparable; others are treated as missing.
    """
    company_a = company_b = score_a = score_b = None

    if sym_a:
        detail = await report_service.get_company_detail(sym_a.upper(), db)
        if _is_listed_detail(detail):
            company_a = detail
            scores = await report_service.get_company_scores(sym_a.upper(), db, limit=1)
            score_a = scores[0] if scores else None

    if sym_b:
        detail = await report_service.get_company_detail(sym_b.upper(), db)
        if _is_listed_detail(detail):
            company_b = detail
            scores = await report_service.get_company_scores(sym_b.upper(), db, limit=1)
            score_b = scores[0] if scores else None

    return {
        "sym_a": (sym_a or "").upper(),
        "sym_b": (sym_b or "").upper(),
        "company_a": company_a,
        "company_b": company_b,
        "score_a": score_a,
        "score_b": score_b,
    }


@router.post("/watchlist-toggle/{symbol}", response_class=HTMLResponse)
async def watchlist_toggle_partial(
    request: Request,
    symbol: str,
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    """Add/remove *symbol* from the watchlist and return the refreshed button."""
    try:
        sym = symbol.upper()
        watched = sym in await watchlist_service.watched_symbols(db)
        if watched:
            await watchlist_service.remove_from_watchlist(db, sym)
            watched = False
        else:
            added = await watchlist_service.add_to_watchlist(db, sym)
            watched = added is not None
        await db.commit()
        return templates.TemplateResponse(
            request=request,
            name="partials/watchlist_button.html",
            context={"symbol": sym, "watched": watched},
        )
    except Exception as exc:
        _log.error("partials.watchlist_toggle.error", symbol=symbol, error=str(exc))
        return _error_html(request, "Failed to update watchlist.")


async def _watchlist_table_response(
    request: Request, db: AsyncSession
) -> HTMLResponse:
    items = await watchlist_service.list_watchlist(db)
    return templates.TemplateResponse(
        request=request,
        name="partials/watchlist_table.html",
        context={"items": items},
    )


@router.get("/watchlist-table", response_class=HTMLResponse)
async def watchlist_table_partial(
    request: Request,
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    try:
        return await _watchlist_table_response(request, db)
    except Exception as exc:
        _log.error("partials.watchlist_table.error", error=str(exc))
        return _error_html(request, "Failed to load watchlist.")


@router.get("/watchlist-search", response_class=HTMLResponse)
async def watchlist_search_partial(
    request: Request,
    q: str = Query(default=""),
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    """Typeahead for the watchlist add box — results carry add buttons."""
    try:
        query = q.strip()
        results = (
            await report_service.search_companies(db, q=query, limit=8) if query else []
        )
        watched = await watchlist_service.watched_symbols(db)
        return templates.TemplateResponse(
            request=request,
            name="partials/watchlist_search_results.html",
            context={"results": results, "query": query, "watched": watched},
        )
    except Exception as exc:
        _log.error("partials.watchlist_search.error", error=str(exc))
        return _error_html(request, "Search failed.")


@router.post("/watchlist-add/{symbol}", response_class=HTMLResponse)
async def watchlist_add_partial(
    request: Request,
    symbol: str,
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    """Add *symbol* and return the refreshed watchlist table."""
    try:
        await watchlist_service.add_to_watchlist(db, symbol.upper())
        await db.commit()
        return await _watchlist_table_response(request, db)
    except Exception as exc:
        _log.error("partials.watchlist_add.error", symbol=symbol, error=str(exc))
        return _error_html(request, f"Failed to add {symbol.upper()} to watchlist.")


@router.post("/watchlist-remove/{symbol}", response_class=HTMLResponse)
async def watchlist_remove_partial(
    request: Request,
    symbol: str,
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    """Remove *symbol* and return the refreshed watchlist table."""
    try:
        await watchlist_service.remove_from_watchlist(db, symbol.upper())
        await db.commit()
        return await _watchlist_table_response(request, db)
    except Exception as exc:
        _log.error("partials.watchlist_remove.error", symbol=symbol, error=str(exc))
        return _error_html(request, f"Failed to remove {symbol.upper()} from watchlist.")


@router.get("/coverage-report", response_class=HTMLResponse)
async def coverage_report_partial(
    request: Request,
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    """Field-coverage report: which fundamentals fields are missing, and where."""
    try:
        report = await report_service.get_field_coverage(db)
        return templates.TemplateResponse(
            request=request,
            name="partials/coverage_report.html",
            context={"report": report},
        )
    except Exception as exc:
        _log.error("partials.coverage_report.error", error=str(exc))
        return _error_html(request, "Failed to build the coverage report.")


# ── Insights partials ────────────────────────────────────────────────────────


@router.get("/insights-cagr-table", response_class=HTMLResponse)
async def insights_cagr_table(
    request: Request,
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    try:
        rows = await insights_service.get_all_cagr_rankings(db)
        return templates.TemplateResponse(
            request=request,
            name="partials/insights_cagr_table.html",
            context={"rows": rows, "translations": LAYMAN_TRANSLATIONS},
        )
    except Exception as exc:
        _log.error("partials.insights_cagr_table.error", error=str(exc))
        return _error_html(request, "Failed to load CAGR rankings.")


@router.get("/insights-cagr/{symbol}", response_class=HTMLResponse)
async def insights_cagr_detail(
    request: Request,
    symbol: str,
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    try:
        data = await insights_service.get_cagr_data(symbol.upper(), db)
        return templates.TemplateResponse(
            request=request,
            name="partials/insights_cagr_detail.html",
            context={"cagr": data, "translations": LAYMAN_TRANSLATIONS},
        )
    except Exception as exc:
        _log.error("partials.insights_cagr.error", symbol=symbol, error=str(exc))
        return _error_html(request, f"Failed to load CAGR data for {symbol.upper()}.")


@router.get("/insights-pareto", response_class=HTMLResponse)
async def insights_pareto(
    request: Request,
    type: str = Query(default="returns", pattern="^(returns|volume)$"),
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    try:
        data = await insights_service.get_pareto_data(db, analysis_type=type)
        return templates.TemplateResponse(
            request=request,
            name="partials/insights_pareto.html",
            context={"pareto": data, "translations": LAYMAN_TRANSLATIONS},
        )
    except Exception as exc:
        _log.error("partials.insights_pareto.error", error=str(exc))
        return _error_html(request, "Failed to load Pareto analysis.")


@router.get("/insights-allocation", response_class=HTMLResponse)
async def insights_allocation(
    request: Request,
    age: int = Query(default=30, ge=1, le=120),
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    try:
        data = await insights_service.get_asset_allocation(age, db)
        return templates.TemplateResponse(
            request=request,
            name="partials/insights_allocation.html",
            context={"allocation": data, "translations": LAYMAN_TRANSLATIONS},
        )
    except Exception as exc:
        _log.error("partials.insights_allocation.error", error=str(exc))
        return _error_html(request, "Failed to compute asset allocation.")


@router.get("/insights-valuation/{symbol}", response_class=HTMLResponse)
async def insights_valuation(
    request: Request,
    symbol: str,
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    try:
        data = await insights_service.get_valuation_data(symbol.upper(), db)
        return templates.TemplateResponse(
            request=request,
            name="partials/insights_valuation.html",
            context={"valuation": data, "translations": LAYMAN_TRANSLATIONS},
        )
    except Exception as exc:
        _log.error("partials.insights_valuation.error", symbol=symbol, error=str(exc))
        return _error_html(request, f"Failed to load valuation for {symbol.upper()}.")
