"""HTML page route handlers for the HTMX-driven UI."""
import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.insights import LAYMAN_TRANSLATIONS
from app.core.db import get_session
from app.core.templates import templates
from app.services import insights_service, report_service, watchlist_service
from app.services.drivers import extract_drivers

router = APIRouter(tags=["pages"])
_log = structlog.get_logger(__name__)


def _wants_json(request: Request) -> bool:
    """True when the client prefers JSON over HTML (API / Accept header).

    Mirrors companies._is_browser_request inverted: browsers send text/html
    first; API clients send application/json.
    """
    accept = request.headers.get("accept", "")
    if not accept:
        return False
    return "application/json" in accept.split(",")[0]


@router.get("/", response_class=HTMLResponse)
async def today(
    request: Request,
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    """Decision desk: what changed, what's worth a look, and how fresh the data is."""
    summary = await report_service.get_scoring_run_summary(db)
    changes = await report_service.get_score_changes(db, movers_limit=8)
    watched = await watchlist_service.watched_symbols(db)

    # Top conviction ideas: highest-scoring BUYs, annotated with drivers.
    buys = await report_service.get_top_signals(db, signal="BUY", limit=6)
    ideas = [
        {
            "row": row,
            "drivers": extract_drivers(
                row.pillar_coverage, is_bank=row.is_bank, limit=2
            ),
        }
        for row in buys
    ]

    _log.info("pages.today")
    return templates.TemplateResponse(
        request=request,
        name="pages/today.html",
        context={
            "active_page": "today",
            "summary": summary,
            "changes": changes,
            "ideas": ideas,
            "watched": watched,
        },
    )


# Screener HTML + JSON share /analyzer/screener — see app/api/screener.py


@router.get("/watchlist")
async def watchlist_page(
    request: Request,
    db: AsyncSession = Depends(get_session),
) -> Response:
    items = await watchlist_service.list_watchlist(db)
    if _wants_json(request):
        return JSONResponse([i.model_dump(mode="json") for i in items])

    watched_syms = {i.symbol for i in items}
    changes = await report_service.get_score_changes(db, movers_limit=50)
    my_flips = [c for c in changes.signal_flips if c.symbol in watched_syms]
    my_movers = [c for c in changes.top_movers if c.symbol in watched_syms]
    _log.info("pages.watchlist", items=len(items))
    return templates.TemplateResponse(
        request=request,
        name="pages/watchlist.html",
        context={
            "active_page": "watchlist",
            "items": items,
            "my_flips": my_flips,
            "my_movers": my_movers,
        },
    )


@router.get("/compare", response_class=HTMLResponse)
async def compare_page(
    request: Request,
    sym_a: str | None = None,
    sym_b: str | None = None,
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    from app.api.partials import _build_compare_context

    context = await _build_compare_context(sym_a, sym_b, db)
    context["active_page"] = "compare"
    _log.info("pages.compare", sym_a=sym_a, sym_b=sym_b)
    return templates.TemplateResponse(
        request=request,
        name="pages/compare.html",
        context=context,
    )


@router.get("/insights", response_class=HTMLResponse)
async def insights_page(
    request: Request,
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    companies = await insights_service.get_company_list_for_selector(db)
    macro = await insights_service.get_macro_for_insights(db)
    _log.info("pages.insights")
    return templates.TemplateResponse(
        request=request,
        name="pages/insights.html",
        context={
            "active_page": "insights",
            "companies": companies,
            "macro": macro,
            "translations": LAYMAN_TRANSLATIONS,
        },
    )


@router.get("/pipeline", response_class=HTMLResponse)
async def pipeline_page(request: Request) -> HTMLResponse:
    _log.info("pages.pipeline")
    return templates.TemplateResponse(
        request=request,
        name="pages/pipeline.html",
        context={"active_page": "pipeline"},
    )


@router.get("/pipeline/status-partial", response_class=HTMLResponse)
async def pipeline_status_partial(
    request: Request,
    db: AsyncSession = Depends(get_session),
) -> HTMLResponse:
    from sqlalchemy import func, select

    from app.models.annual_fundamental import AnnualFundamental
    from app.models.company import Company, actively_listed
    from app.models.composite_score import CompositeScore
    from app.models.daily_price import DailyPrice
    from app.models.macro_snapshot import MacroSnapshot
    from app.models.quarterly_fundamental import QuarterlyFundamental

    async def count(model) -> int:
        result = await db.execute(select(func.count()).select_from(model))
        return int(result.scalar_one() or 0)

    # Count only actively listed companies — matches scoring + UI discovery surfaces
    companies_result = await db.execute(
        select(func.count()).select_from(Company).where(actively_listed())
    )
    companies_count = int(companies_result.scalar_one() or 0)

    # Companies present in the latest scoring run (not historical score rows)
    scored_count = await report_service.get_scored_companies_count(db)

    latest_macro = await db.execute(
        select(MacroSnapshot.snapshot_date).order_by(MacroSnapshot.snapshot_date.desc()).limit(1)
    )
    latest_score = await db.execute(
        select(CompositeScore.scored_at).order_by(CompositeScore.scored_at.desc()).limit(1)
    )
    status = {
        "companies": companies_count,
        "daily_prices": await count(DailyPrice),
        "annual_fundamentals": await count(AnnualFundamental),
        "quarterly_fundamentals": await count(QuarterlyFundamental),
        "macro_snapshots": await count(MacroSnapshot),
        "composite_scores": scored_count,
        "latest_macro_date": latest_macro.scalar_one_or_none(),
        "latest_score_at": latest_score.scalar_one_or_none(),
    }
    return templates.TemplateResponse(
        request=request, name="partials/pipeline_status.html", context={"status": status}
    )
