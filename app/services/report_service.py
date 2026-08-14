"""Report service: read-only DB queries for API route handlers."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

import structlog
from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Subquery

from app.models.annual_fundamental import AnnualFundamental
from app.models.company import Company, actively_listed
from app.models.composite_score import CompositeScore
from app.models.daily_price import DailyPrice
from app.models.macro_snapshot import MacroSnapshot
from app.models.quarterly_fundamental import QuarterlyFundamental
from app.models.sector import Sector
from app.schemas.company import (
    CompanyDetail,
    CompanyListItem,
    CompanySearchItem,
    CompositeScoreSummary,
    PaginatedResponse,
)
from app.schemas.fundamental import (
    AnnualFundamentalSchema,
    FundamentalsResponse,
    QuarterlyFundamentalSchema,
)
from app.schemas.price import PriceHistoryResponse, PricePoint
from app.schemas.score import (
    ChangesResponse,
    CompositeScoreResponse,
    ScoreChangeRow,
    ScreenerRow,
    ScoringRunSummary,
    SectorSummary,
)

_log = structlog.get_logger(__name__)


def _latest_score_sq() -> Subquery:
    """Per-company max(scored_at) — always join through this for 'current' scores."""
    return (
        select(
            CompositeScore.company_id,
            func.max(CompositeScore.scored_at).label("max_scored_at"),
        )
        .group_by(CompositeScore.company_id)
        .subquery()
    )


def _latest_price_sq() -> Subquery:
    """Per-company latest close via max(date)."""
    latest_price_date_sq = (
        select(
            DailyPrice.company_id,
            func.max(DailyPrice.date).label("max_date"),
        )
        .group_by(DailyPrice.company_id)
        .subquery()
    )
    return (
        select(
            DailyPrice.company_id,
            DailyPrice.close.label("latest_close"),
        )
        .join(
            latest_price_date_sq,
            and_(
                DailyPrice.company_id == latest_price_date_sq.c.company_id,
                DailyPrice.date == latest_price_date_sq.c.max_date,
            ),
        )
        .subquery()
    )


async def _global_latest_scored_at(db: AsyncSession) -> datetime | None:
    """Timestamp of the most recent scoring run (shared across the universe)."""
    result = await db.execute(select(func.max(CompositeScore.scored_at)))
    return result.scalar_one_or_none()


async def get_scored_companies_count(db: AsyncSession) -> int:
    """Count actively listed companies scored in the latest scoring run."""
    latest_sq = _latest_score_sq()
    global_latest = await _global_latest_scored_at(db)
    if global_latest is None:
        return 0
    result = await db.execute(
        select(func.count())
        .select_from(CompositeScore)
        .join(Company, CompositeScore.company_id == Company.id)
        .join(
            latest_sq,
            and_(
                CompositeScore.company_id == latest_sq.c.company_id,
                CompositeScore.scored_at == latest_sq.c.max_scored_at,
            ),
        )
        .where(
            actively_listed(),
            CompositeScore.scored_at == global_latest,
        )
    )
    return int(result.scalar_one() or 0)


async def get_companies(
    db: AsyncSession,
    sector: str | None = None,
    is_bank: bool | None = None,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> PaginatedResponse[CompanyListItem]:
    """Return paginated, filtered company list."""
    log = _log.bind(fn="get_companies")

    base_stmt = (
        select(Company, Sector.name.label("sector_name"))
        .outerjoin(Sector, Company.sector_id == Sector.id)
        .where(actively_listed())
    )

    if sector is not None:
        base_stmt = base_stmt.where(Sector.slug == sector)
    if is_bank is not None:
        base_stmt = base_stmt.where(Company.is_bank.is_(is_bank))
    if search is not None:
        pattern = f"%{search}%"
        base_stmt = base_stmt.where(
            Company.symbol.ilike(pattern) | Company.name.ilike(pattern)
        )

    count_result = await db.execute(
        select(func.count()).select_from(base_stmt.subquery())
    )
    total = int(count_result.scalar_one() or 0)

    rows_result = await db.execute(
        base_stmt.order_by(Company.symbol).limit(limit).offset(offset)
    )
    rows = rows_result.all()

    items = [
        CompanyListItem(
            symbol=row.Company.symbol,
            name=row.Company.name,
            sector_name=row.sector_name,
            is_bank=row.Company.is_bank,
            is_active=row.Company.is_active,
        )
        for row in rows
    ]

    log.info("report_service.get_companies", total=total, returned=len(items))
    return PaginatedResponse[CompanyListItem](
        total=total, limit=limit, offset=offset, items=items
    )


async def search_companies(
    db: AsyncSession,
    q: str,
    limit: int = 8,
) -> list[CompanySearchItem]:
    """Typeahead search over symbol + name with the latest signal attached.

    Symbol-prefix matches sort first so typing "EN" surfaces ENGRO before
    companies that merely contain "en" in their name.
    """
    pattern = f"%{q}%"
    prefix = f"{q}%"

    latest_sq = _latest_score_sq()

    stmt = (
        select(
            Company,
            Sector.name.label("sector_name"),
            CompositeScore.signal,
            CompositeScore.composite_score,
        )
        .outerjoin(Sector, Company.sector_id == Sector.id)
        .outerjoin(latest_sq, Company.id == latest_sq.c.company_id)
        .outerjoin(
            CompositeScore,
            and_(
                CompositeScore.company_id == latest_sq.c.company_id,
                CompositeScore.scored_at == latest_sq.c.max_scored_at,
            ),
        )
        .where(
            actively_listed(),
            Company.symbol.ilike(pattern) | Company.name.ilike(pattern),
        )
        .order_by(
            case((Company.symbol.ilike(prefix), 0), else_=1),
            Company.symbol,
        )
        .limit(limit)
    )
    rows = (await db.execute(stmt)).all()

    return [
        CompanySearchItem(
            symbol=row.Company.symbol,
            name=row.Company.name,
            sector_name=row.sector_name,
            is_bank=row.Company.is_bank,
            signal=row.signal,
            composite_score=row.composite_score,
        )
        for row in rows
    ]


async def get_score_changes(
    db: AsyncSession,
    *,
    movers_limit: int = 10,
) -> ChangesResponse:
    """Compare each company's two most recent scores: signal flips + biggest moves.

    Uses a per-company row_number window (rn 1 = latest, rn 2 = previous run).
    Companies scored only once appear with prev fields as None but are excluded
    from movers/flips since there is nothing to compare.
    """
    log = _log.bind(fn="get_score_changes")

    global_latest = await _global_latest_scored_at(db)
    if global_latest is None:
        return ChangesResponse(
            latest_run_at=None,
            previous_run_at=None,
            signal_flips=[],
            top_movers=[],
        )

    rn = (
        func.row_number()
        .over(
            partition_by=CompositeScore.company_id,
            order_by=CompositeScore.scored_at.desc(),
        )
        .label("rn")
    )
    recent_sq = select(CompositeScore, rn).subquery()

    stmt = (
        select(
            recent_sq,
            Company.symbol,
            Company.name,
            Company.is_bank,
            Sector.name.label("sector_name"),
        )
        .join(Company, recent_sq.c.company_id == Company.id)
        .outerjoin(Sector, Company.sector_id == Sector.id)
        .where(recent_sq.c.rn <= 2, actively_listed())
    )
    rows = (await db.execute(stmt)).all()

    latest_by_cid: dict[int, object] = {}
    prev_by_cid: dict[int, object] = {}
    for row in rows:
        if row.rn == 1:
            # Drop companies not present in the latest scoring run (stale leftovers).
            if row.scored_at != global_latest:
                continue
            latest_by_cid[row.company_id] = row
        else:
            prev_by_cid[row.company_id] = row

    changes: list[ScoreChangeRow] = []
    for cid, latest in latest_by_cid.items():
        prev = prev_by_cid.get(cid)
        if prev is None:
            continue
        delta = latest.composite_score - prev.composite_score
        changes.append(
            ScoreChangeRow(
                symbol=latest.symbol,
                name=latest.name,
                sector=latest.sector_name,
                is_bank=latest.is_bank,
                scored_at=latest.scored_at,
                prev_scored_at=prev.scored_at,
                composite_score=latest.composite_score,
                prev_score=prev.composite_score,
                delta=delta,
                signal=latest.signal,
                prev_signal=prev.signal,
                signal_changed=latest.signal != prev.signal,
                confidence=latest.confidence,
            )
        )

    signal_flips = sorted(
        (c for c in changes if c.signal_changed),
        key=lambda c: abs(c.delta or 0),
        reverse=True,
    )
    # Ignore rounding noise — a "mover" must shift by at least half a point.
    _MIN_MOVE = Decimal("0.5")
    top_movers = sorted(
        (
            c
            for c in changes
            if (not c.signal_changed)
            and c.delta is not None
            and abs(c.delta) >= _MIN_MOVE
        ),
        key=lambda c: abs(c.delta or 0),
        reverse=True,
    )[:movers_limit]

    latest_run_at = max((c.scored_at for c in changes), default=None)
    previous_run_at = max(
        (c.prev_scored_at for c in changes if c.prev_scored_at), default=None
    )

    log.info(
        "report_service.get_score_changes",
        compared=len(changes),
        flips=len(signal_flips),
    )
    return ChangesResponse(
        latest_run_at=latest_run_at,
        previous_run_at=previous_run_at,
        signal_flips=signal_flips,
        top_movers=top_movers,
    )


async def get_company_detail(
    symbol: str, db: AsyncSession
) -> CompanyDetail | None:
    """Return full detail for a single company including latest score and price."""
    log = _log.bind(fn="get_company_detail", symbol=symbol)

    company_result = await db.execute(
        select(Company, Sector.name.label("sector_name"))
        .outerjoin(Sector, Company.sector_id == Sector.id)
        .where(Company.symbol == symbol)
    )
    row = company_result.first()
    if row is None:
        log.info("report_service.get_company_detail.not_found")
        return None

    company = row.Company
    sector_name: str | None = row.sector_name

    score_result = await db.execute(
        select(CompositeScore)
        .where(CompositeScore.company_id == company.id)
        .order_by(CompositeScore.scored_at.desc())
        .limit(1)
    )
    latest_score_row = score_result.scalar_one_or_none()
    latest_score: CompositeScoreSummary | None = None
    if latest_score_row is not None:
        latest_score = CompositeScoreSummary(
            composite_score=latest_score_row.composite_score,
            signal=latest_score_row.signal,
            signal_strength=latest_score_row.signal_strength,
            universe_rank=latest_score_row.universe_rank,
            sector_rank=latest_score_row.sector_rank,
            scored_at=latest_score_row.scored_at,
        )

    price_result = await db.execute(
        select(DailyPrice.close)
        .where(DailyPrice.company_id == company.id)
        .order_by(DailyPrice.date.desc())
        .limit(1)
    )
    latest_close: Decimal | None = price_result.scalar_one_or_none()

    log.info("report_service.get_company_detail.found")
    return CompanyDetail(
        symbol=company.symbol,
        name=company.name,
        sector_name=sector_name,
        is_bank=company.is_bank,
        is_active=company.is_active,
        listing_status=company.listing_status,
        listed_on=company.listed_on,
        shares_outstanding=company.shares_outstanding,
        latest_score=latest_score,
        latest_close=latest_close,
    )


async def get_company_scores(
    symbol: str,
    db: AsyncSession,
    limit: int = 10,
) -> list[CompositeScoreResponse]:
    """Return historical composite scores for a company, most recent first."""
    log = _log.bind(fn="get_company_scores", symbol=symbol)

    company_result = await db.execute(
        select(Company.id).where(Company.symbol == symbol)
    )
    company_id: int | None = company_result.scalar_one_or_none()
    if company_id is None:
        log.info("report_service.get_company_scores.not_found")
        return []

    scores_result = await db.execute(
        select(CompositeScore)
        .where(CompositeScore.company_id == company_id)
        .order_by(CompositeScore.scored_at.desc())
        .limit(limit)
    )
    scores = scores_result.scalars().all()
    log.info("report_service.get_company_scores.loaded", rows=len(scores))
    return [CompositeScoreResponse.model_validate(s) for s in scores]


async def get_company_prices(
    symbol: str,
    db: AsyncSession,
    days: int = 365,
) -> PriceHistoryResponse | None:
    """Return OHLCV price history for a company for the last N calendar days."""
    log = _log.bind(fn="get_company_prices", symbol=symbol)

    company_result = await db.execute(
        select(Company.id).where(Company.symbol == symbol)
    )
    company_id: int | None = company_result.scalar_one_or_none()
    if company_id is None:
        log.info("report_service.get_company_prices.not_found")
        return None

    since = date.today() - timedelta(days=days)
    prices_result = await db.execute(
        select(DailyPrice)
        .where(
            DailyPrice.company_id == company_id,
            DailyPrice.date >= since,
        )
        .order_by(DailyPrice.date.asc())
    )
    prices = prices_result.scalars().all()
    log.info("report_service.get_company_prices.loaded", rows=len(prices))

    return PriceHistoryResponse(
        symbol=symbol,
        prices=[PricePoint.model_validate(p) for p in prices],
    )


async def get_company_fundamentals(
    symbol: str, db: AsyncSession
) -> FundamentalsResponse | None:
    """Return annual and quarterly fundamentals for a company."""
    log = _log.bind(fn="get_company_fundamentals", symbol=symbol)

    company_result = await db.execute(
        select(Company.id).where(Company.symbol == symbol)
    )
    company_id: int | None = company_result.scalar_one_or_none()
    if company_id is None:
        log.info("report_service.get_company_fundamentals.not_found")
        return None

    annual_result = await db.execute(
        select(AnnualFundamental)
        .where(AnnualFundamental.company_id == company_id)
        .order_by(AnnualFundamental.fiscal_year.desc())
    )
    annuals = annual_result.scalars().all()

    quarterly_result = await db.execute(
        select(QuarterlyFundamental)
        .where(QuarterlyFundamental.company_id == company_id)
        .order_by(
            QuarterlyFundamental.fiscal_year.desc(),
            QuarterlyFundamental.quarter.desc(),
        )
    )
    quarterlies = quarterly_result.scalars().all()

    log.info(
        "report_service.get_company_fundamentals.loaded",
        annual=len(annuals),
        quarterly=len(quarterlies),
    )
    return FundamentalsResponse(
        symbol=symbol,
        annual=[AnnualFundamentalSchema.model_validate(a) for a in annuals],
        quarterly=[QuarterlyFundamentalSchema.model_validate(q) for q in quarterlies],
    )


async def get_screener(
    db: AsyncSession,
    signal: str | None = None,
    sector: str | None = None,
    is_bank: bool | None = None,
    min_score: float | None = None,
    sort_by: str = "composite_score",
    limit: int = 50,
    offset: int = 0,
) -> PaginatedResponse[ScreenerRow]:
    """Return actively listed companies from the latest scoring run only.

    Uses each company's max(scored_at) and further requires that timestamp to
    equal the universe's most recent scoring run — so names dropped from the
    latest run (illiquid, delisted mid-cycle, etc.) do not linger with stale
    signals.
    """
    log = _log.bind(fn="get_screener")

    global_latest = await _global_latest_scored_at(db)
    if global_latest is None:
        return PaginatedResponse[ScreenerRow](
            total=0, limit=limit, offset=offset, items=[]
        )

    latest_sq = _latest_score_sq()
    latest_price_sq = _latest_price_sq()

    base_stmt = (
        select(
            CompositeScore,
            Company,
            Sector.name.label("sector_name"),
            latest_price_sq.c.latest_close,
        )
        .join(Company, CompositeScore.company_id == Company.id)
        .outerjoin(Sector, Company.sector_id == Sector.id)
        .join(
            latest_sq,
            and_(
                CompositeScore.company_id == latest_sq.c.company_id,
                CompositeScore.scored_at == latest_sq.c.max_scored_at,
            ),
        )
        .outerjoin(
            latest_price_sq,
            CompositeScore.company_id == latest_price_sq.c.company_id,
        )
        .where(
            actively_listed(),
            CompositeScore.scored_at == global_latest,
        )
    )

    if signal is not None:
        base_stmt = base_stmt.where(CompositeScore.signal == signal)
    if sector is not None:
        base_stmt = base_stmt.where(Sector.slug == sector)
    if is_bank is not None:
        base_stmt = base_stmt.where(Company.is_bank.is_(is_bank))
    if min_score is not None:
        base_stmt = base_stmt.where(
            CompositeScore.composite_score >= min_score
        )

    count_result = await db.execute(
        select(func.count()).select_from(base_stmt.subquery())
    )
    total = int(count_result.scalar_one() or 0)

    if sort_by == "universe_rank":
        order_col = CompositeScore.universe_rank.asc()
    elif sort_by == "symbol":
        order_col = Company.symbol.asc()
    else:
        order_col = CompositeScore.composite_score.desc()

    rows_result = await db.execute(
        base_stmt.order_by(order_col).limit(limit).offset(offset)
    )
    rows = rows_result.all()

    items = [
        ScreenerRow(
            symbol=row.Company.symbol,
            name=row.Company.name,
            sector=row.sector_name,
            is_bank=row.Company.is_bank,
            signal=row.CompositeScore.signal,
            signal_strength=row.CompositeScore.signal_strength,
            composite_score=row.CompositeScore.composite_score,
            quality_score=row.CompositeScore.quality_score,
            valuation_score=row.CompositeScore.valuation_score,
            growth_score=row.CompositeScore.growth_score,
            health_score=row.CompositeScore.health_score,
            profitability_score=row.CompositeScore.profitability_score,
            asset_quality_score=row.CompositeScore.asset_quality_score,
            capital_score=row.CompositeScore.capital_score,
            universe_rank=row.CompositeScore.universe_rank,
            sector_rank=row.CompositeScore.sector_rank,
            latest_close=row.latest_close,
            scored_at=row.CompositeScore.scored_at,
            data_quality_score=row.CompositeScore.data_quality_score,
            pillar_coverage=row.CompositeScore.pillar_coverage,
            confidence=row.CompositeScore.confidence,
        )
        for row in rows
    ]

    log.info("report_service.get_screener", total=total, returned=len(items))
    return PaginatedResponse[ScreenerRow](
        total=total, limit=limit, offset=offset, items=items
    )


async def get_scoring_run_summary(db: AsyncSession) -> ScoringRunSummary:
    """Return aggregate counts for actively listed names in the latest scoring run."""
    log = _log.bind(fn="get_scoring_run_summary")

    global_latest = await _global_latest_scored_at(db)
    if global_latest is None:
        return ScoringRunSummary(
            total_scored=0,
            buy_count=0,
            hold_count=0,
            sell_count=0,
            nocall_count=0,
            last_scored_at=None,
            latest_price_date=None,
            macro_sbp_rate=None,
            macro_cpi_yoy=None,
            macro_pkr_usd=None,
        )

    latest_sq = _latest_score_sq()

    agg_result = await db.execute(
        select(
            func.sum(
                case((CompositeScore.signal == "BUY", 1), else_=0)
            ).label("buy_count"),
            func.sum(
                case((CompositeScore.signal == "HOLD", 1), else_=0)
            ).label("hold_count"),
            func.sum(
                case((CompositeScore.signal == "SELL", 1), else_=0)
            ).label("sell_count"),
            func.sum(
                case(
                    (CompositeScore.signal == "INSUFFICIENT_RELIABLE_DATA", 1),
                    else_=0,
                )
            ).label("nocall_count"),
            func.max(CompositeScore.scored_at).label("last_scored_at"),
        )
        .join(Company, CompositeScore.company_id == Company.id)
        .join(
            latest_sq,
            and_(
                CompositeScore.company_id == latest_sq.c.company_id,
                CompositeScore.scored_at == latest_sq.c.max_scored_at,
            ),
        )
        .where(
            actively_listed(),
            CompositeScore.scored_at == global_latest,
        )
    )
    row = agg_result.first()

    macro_result = await db.execute(
        select(
            MacroSnapshot.sbp_policy_rate,
            MacroSnapshot.cpi_yoy,
            MacroSnapshot.pkr_usd,
        )
        .order_by(MacroSnapshot.snapshot_date.desc())
        .limit(1)
    )
    macro_row = macro_result.first()

    price_date_result = await db.execute(
        select(func.max(DailyPrice.date))
    )
    latest_price_date = price_date_result.scalar_one_or_none()

    buy_count = int(row.buy_count or 0) if row else 0
    hold_count = int(row.hold_count or 0) if row else 0
    sell_count = int(row.sell_count or 0) if row else 0
    nocall_count = int(row.nocall_count or 0) if row else 0
    total = buy_count + hold_count + sell_count + nocall_count
    log.info("report_service.get_scoring_run_summary", total=total)

    return ScoringRunSummary(
        total_scored=total,
        buy_count=buy_count,
        hold_count=hold_count,
        sell_count=sell_count,
        nocall_count=nocall_count,
        last_scored_at=row.last_scored_at if row else None,
        latest_price_date=latest_price_date,
        macro_sbp_rate=macro_row.sbp_policy_rate if macro_row else None,
        macro_cpi_yoy=macro_row.cpi_yoy if macro_row else None,
        macro_pkr_usd=macro_row.pkr_usd if macro_row else None,
    )


# Fields the scoring model actually consumes, checked in the coverage report.
_COVERAGE_FIELDS: list[tuple[str, str]] = [
    ("revenue", "Revenue"),
    ("net_profit", "Net profit"),
    ("eps", "EPS"),
    ("roe", "ROE"),
    ("roa", "ROA"),
    ("net_margin", "Net margin"),
    ("pe_ratio", "P/E"),
    ("pb_ratio", "P/B"),
    ("dividend_yield", "Dividend yield"),
    ("total_assets", "Total assets"),
    ("total_equity", "Total equity"),
    ("total_liabilities", "Total liabilities"),
    ("long_term_debt", "Long-term debt"),
    ("debt_to_equity", "Debt/equity"),
    ("interest_coverage", "Interest coverage"),
    ("current_ratio", "Current ratio"),
    ("ev_ebitda", "EV/EBITDA"),
    ("revenue_growth_yoy", "Revenue growth YoY"),
    ("earnings_growth_yoy", "Earnings growth YoY"),
]


async def get_field_coverage(db: AsyncSession, worst_limit: int = 20) -> dict:
    """Field-level coverage report over each company's latest annual row.

    Returns per-field fill rates across active companies plus the companies
    with the most missing fields, so silent data gaps become visible.
    """
    latest_fy_sq = (
        select(
            AnnualFundamental.company_id,
            func.max(AnnualFundamental.fiscal_year).label("max_fy"),
        )
        .group_by(AnnualFundamental.company_id)
        .subquery()
    )

    rows = (
        await db.execute(
            select(Company.symbol, Company.name, Company.is_bank, AnnualFundamental)
            .join(latest_fy_sq, Company.id == latest_fy_sq.c.company_id)
            .join(
                AnnualFundamental,
                and_(
                    AnnualFundamental.company_id == latest_fy_sq.c.company_id,
                    AnnualFundamental.fiscal_year == latest_fy_sq.c.max_fy,
                ),
            )
            .where(actively_listed())
            .order_by(Company.symbol)
        )
    ).all()

    total_active = int(
        (
            await db.execute(
                select(func.count())
                .select_from(Company)
                .where(actively_listed())
            )
        ).scalar_one()
        or 0
    )

    field_present: dict[str, int] = {attr: 0 for attr, _ in _COVERAGE_FIELDS}
    companies: list[dict] = []
    for row in rows:
        fund = row.AnnualFundamental
        missing: list[str] = []
        for attr, label in _COVERAGE_FIELDS:
            if getattr(fund, attr, None) is not None:
                field_present[attr] += 1
            else:
                missing.append(label)
        companies.append(
            {
                "symbol": row.symbol,
                "name": row.name,
                "fiscal_year": fund.fiscal_year,
                "missing_count": len(missing),
                "missing": missing,
            }
        )

    with_fundamentals = len(rows)
    fields = [
        {
            "attr": attr,
            "label": label,
            "present": field_present[attr],
            "total": with_fundamentals,
            "pct": (field_present[attr] / with_fundamentals * 100)
            if with_fundamentals
            else 0.0,
        }
        for attr, label in _COVERAGE_FIELDS
    ]
    worst = sorted(
        (c for c in companies if c["missing_count"] > 0),
        key=lambda c: c["missing_count"],
        reverse=True,
    )[:worst_limit]

    return {
        "total_active": total_active,
        "with_fundamentals": with_fundamentals,
        "without_fundamentals": max(total_active - with_fundamentals, 0),
        "fields": fields,
        "worst": worst,
    }


async def get_sectors(db: AsyncSession) -> list[SectorSummary]:
    """Return all sectors ordered by name."""
    result = await db.execute(select(Sector).order_by(Sector.name))
    sectors = result.scalars().all()
    return [SectorSummary(slug=s.slug, name=s.name) for s in sectors]


async def get_top_signals(
    db: AsyncSession,
    signal: str = "BUY",
    limit: int = 5,
) -> list[ScreenerRow]:
    """Return top-scoring companies for a given signal."""
    result = await get_screener(
        db, signal=signal, sort_by="composite_score", limit=limit
    )
    return result.items
