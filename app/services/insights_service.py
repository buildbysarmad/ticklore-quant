"""Insights service: read-only DB queries for the Insights page."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import structlog
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.insights import (
    compute_asset_allocation,
    compute_cagr,
    compute_cagr_table,
    compute_eps_growth_projection,
    compute_gordon_growth,
    compute_pareto_returns,
    compute_pareto_volume,
    compute_pb_fair_value,
    compute_pe_fair_value,
    compute_valuation_consensus,
)
from app.models.annual_fundamental import AnnualFundamental
from app.models.company import Company, actively_listed
from app.models.daily_price import DailyPrice
from app.models.macro_snapshot import MacroSnapshot
from app.models.sector import Sector
from app.schemas.insights import (
    AssetAllocationResponse,
    CagrMetric,
    CagrRankingRow,
    CagrResponse,
    ParetoItem,
    ParetoResponse,
    ValuationModel,
    ValuationResponse,
)

_log = structlog.get_logger(__name__)

_TARGET_DATE = date(2026, 12, 31)
_6M_DAYS = 182


# ── Helpers ──────────────────────────────────────────────────────────────────


async def _get_company_id(symbol: str, db: AsyncSession) -> int | None:
    result = await db.execute(select(Company.id).where(Company.symbol == symbol))
    return result.scalar_one_or_none()


async def _get_latest_close(company_id: int, db: AsyncSession) -> Decimal | None:
    result = await db.execute(
        select(DailyPrice.close)
        .where(DailyPrice.company_id == company_id)
        .order_by(DailyPrice.date.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def _get_close_at_date(
    company_id: int, target_date: date, db: AsyncSession
) -> Decimal | None:
    """Get the close price nearest to (but not after) the target_date."""
    result = await db.execute(
        select(DailyPrice.close)
        .where(
            DailyPrice.company_id == company_id,
            DailyPrice.date <= target_date,
        )
        .order_by(DailyPrice.date.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def _get_latest_macro(db: AsyncSession) -> dict:
    result = await db.execute(
        select(
            MacroSnapshot.sbp_policy_rate,
            MacroSnapshot.cpi_yoy,
            MacroSnapshot.pkr_usd,
        )
        .order_by(MacroSnapshot.snapshot_date.desc())
        .limit(1)
    )
    row = result.first()
    if row is None:
        return {"sbp_policy_rate": None, "cpi_yoy": None, "pkr_usd": None}
    return {
        "sbp_policy_rate": row.sbp_policy_rate,
        "cpi_yoy": row.cpi_yoy,
        "pkr_usd": row.pkr_usd,
    }


# ── CAGR ─────────────────────────────────────────────────────────────────────


async def get_cagr_data(symbol: str, db: AsyncSession) -> CagrResponse | None:
    """CAGR breakdown for a single company."""
    log = _log.bind(fn="get_cagr_data", symbol=symbol)

    result = await db.execute(
        select(Company.id, Company.name).where(Company.symbol == symbol)
    )
    row = result.first()
    if row is None:
        log.info("insights_service.cagr.not_found")
        return None
    company_id, company_name = row.id, row.name

    # Annual fundamentals sorted ascending
    af_result = await db.execute(
        select(
            AnnualFundamental.fiscal_year,
            AnnualFundamental.revenue,
            AnnualFundamental.net_profit,
            AnnualFundamental.eps,
        )
        .where(AnnualFundamental.company_id == company_id)
        .order_by(AnnualFundamental.fiscal_year.asc())
        .limit(6)
    )
    fundamentals = [
        {
            "fiscal_year": r.fiscal_year,
            "revenue": float(r.revenue) if r.revenue else None,
            "net_profit": float(r.net_profit) if r.net_profit else None,
            "eps": float(r.eps) if r.eps else None,
        }
        for r in af_result.all()
    ]

    # Price history at key dates
    today = date.today()
    current_close = await _get_latest_close(company_id, db)
    close_1y = await _get_close_at_date(company_id, today - timedelta(days=365), db)
    close_3y = await _get_close_at_date(company_id, today - timedelta(days=365 * 3), db)
    close_5y = await _get_close_at_date(company_id, today - timedelta(days=365 * 5), db)

    price_history = {
        "current_close": float(current_close) if current_close else None,
        "close_1y": float(close_1y) if close_1y else None,
        "close_3y": float(close_3y) if close_3y else None,
        "close_5y": float(close_5y) if close_5y else None,
    }

    cagr_result = compute_cagr_table(fundamentals, price_history)

    log.info("insights_service.cagr.computed", metrics=len(cagr_result["metrics"]))
    return CagrResponse(
        symbol=symbol,
        name=company_name,
        metrics=[CagrMetric(**m) for m in cagr_result["metrics"]],
        rule_of_72_1y=cagr_result["rule_of_72_1y"],
        rule_of_72_3y=cagr_result["rule_of_72_3y"],
        rule_of_72_5y=cagr_result["rule_of_72_5y"],
    )


async def get_all_cagr_rankings(db: AsyncSession) -> list[CagrRankingRow]:
    """Compute 1yr/3yr/5yr price CAGR for all active companies (batch)."""
    log = _log.bind(fn="get_all_cagr_rankings")
    today = date.today()

    # Get all active companies
    cos_result = await db.execute(
        select(Company.id, Company.symbol, Company.name, Sector.name.label("sector_name"))
        .outerjoin(Sector, Company.sector_id == Sector.id)
        .where(actively_listed())
        .order_by(Company.symbol)
    )
    companies = cos_result.all()
    if not companies:
        return []

    company_ids = [c.id for c in companies]

    # Batch: latest close per company
    latest_date_sq = (
        select(
            DailyPrice.company_id,
            func.max(DailyPrice.date).label("max_date"),
        )
        .where(DailyPrice.company_id.in_(company_ids))
        .group_by(DailyPrice.company_id)
        .subquery()
    )
    latest_prices_result = await db.execute(
        select(DailyPrice.company_id, DailyPrice.close)
        .join(
            latest_date_sq,
            and_(
                DailyPrice.company_id == latest_date_sq.c.company_id,
                DailyPrice.date == latest_date_sq.c.max_date,
            ),
        )
    )
    latest_prices = {r.company_id: r.close for r in latest_prices_result.all()}

    # Batch: close prices ~1yr, ~3yr, ~5yr ago (nearest available)
    async def _batch_closes_at(target: date) -> dict[int, Decimal]:
        date_sq = (
            select(
                DailyPrice.company_id,
                func.max(DailyPrice.date).label("max_date"),
            )
            .where(
                DailyPrice.company_id.in_(company_ids),
                DailyPrice.date <= target,
            )
            .group_by(DailyPrice.company_id)
            .subquery()
        )
        result = await db.execute(
            select(DailyPrice.company_id, DailyPrice.close)
            .join(
                date_sq,
                and_(
                    DailyPrice.company_id == date_sq.c.company_id,
                    DailyPrice.date == date_sq.c.max_date,
                ),
            )
        )
        return {r.company_id: r.close for r in result.all()}

    closes_1y = await _batch_closes_at(today - timedelta(days=365))
    closes_3y = await _batch_closes_at(today - timedelta(days=365 * 3))
    closes_5y = await _batch_closes_at(today - timedelta(days=365 * 5))

    # Compute CAGR per company
    rows: list[CagrRankingRow] = []
    for c in companies:
        current = latest_prices.get(c.id)
        if current is None:
            continue

        c1y = closes_1y.get(c.id)
        c3y = closes_3y.get(c.id)
        c5y = closes_5y.get(c.id)

        cagr_1y = compute_cagr(c1y, current, 1) if c1y else None
        cagr_3y = compute_cagr(c3y, current, 3) if c3y else None
        cagr_5y = compute_cagr(c5y, current, 5) if c5y else None

        # Best available CAGR for Rule of 72
        best_cagr = cagr_1y or cagr_3y or cagr_5y
        from app.analysis.insights import compute_rule_of_72

        r72 = compute_rule_of_72(best_cagr * 100) if best_cagr and best_cagr > 0 else None

        rows.append(
            CagrRankingRow(
                symbol=c.symbol,
                name=c.name,
                sector=c.sector_name,
                current_price=round(float(current), 2),
                price_cagr_1y=round(cagr_1y * 100, 2) if cagr_1y else None,
                price_cagr_3y=round(cagr_3y * 100, 2) if cagr_3y else None,
                price_cagr_5y=round(cagr_5y * 100, 2) if cagr_5y else None,
                rule_of_72=round(r72, 1) if r72 else None,
            )
        )

    # Sort by 1yr CAGR descending (None values at end)
    rows.sort(key=lambda r: r.price_cagr_1y if r.price_cagr_1y is not None else float("-inf"), reverse=True)

    log.info("insights_service.cagr_rankings", count=len(rows))
    return rows


# ── Pareto ───────────────────────────────────────────────────────────────────


async def get_pareto_data(
    db: AsyncSession, analysis_type: str = "returns"
) -> ParetoResponse:
    """Pareto analysis for returns or volume."""
    log = _log.bind(fn="get_pareto_data", type=analysis_type)
    today = date.today()

    # Actively listed companies only
    cos_result = await db.execute(
        select(Company.id, Company.symbol, Company.name)
        .where(actively_listed())
    )
    companies = cos_result.all()
    company_ids = [c.id for c in companies]
    company_map = {c.id: {"symbol": c.symbol, "name": c.name} for c in companies}

    if analysis_type == "volume":
        # Total volume last 30 trading days
        vol_result = await db.execute(
            select(
                DailyPrice.company_id,
                func.sum(DailyPrice.volume).label("total_volume"),
            )
            .where(
                DailyPrice.company_id.in_(company_ids),
                DailyPrice.date >= today - timedelta(days=45),
            )
            .group_by(DailyPrice.company_id)
        )
        items = []
        for r in vol_result.all():
            info = company_map.get(r.company_id)
            if info:
                items.append({
                    "symbol": info["symbol"],
                    "name": info["name"],
                    "total_volume": int(r.total_volume or 0),
                })
        result = compute_pareto_volume(items)
    else:
        # 1yr returns
        latest_date_sq = (
            select(
                DailyPrice.company_id,
                func.max(DailyPrice.date).label("max_date"),
            )
            .where(DailyPrice.company_id.in_(company_ids))
            .group_by(DailyPrice.company_id)
            .subquery()
        )
        latest_result = await db.execute(
            select(DailyPrice.company_id, DailyPrice.close)
            .join(
                latest_date_sq,
                and_(
                    DailyPrice.company_id == latest_date_sq.c.company_id,
                    DailyPrice.date == latest_date_sq.c.max_date,
                ),
            )
        )
        latest_map = {r.company_id: r.close for r in latest_result.all()}

        # Close ~1yr ago
        yr_ago_date_sq = (
            select(
                DailyPrice.company_id,
                func.max(DailyPrice.date).label("max_date"),
            )
            .where(
                DailyPrice.company_id.in_(company_ids),
                DailyPrice.date <= today - timedelta(days=365),
            )
            .group_by(DailyPrice.company_id)
            .subquery()
        )
        yr_ago_result = await db.execute(
            select(DailyPrice.company_id, DailyPrice.close)
            .join(
                yr_ago_date_sq,
                and_(
                    DailyPrice.company_id == yr_ago_date_sq.c.company_id,
                    DailyPrice.date == yr_ago_date_sq.c.max_date,
                ),
            )
        )
        yr_ago_map = {r.company_id: r.close for r in yr_ago_result.all()}

        items = []
        for cid, info in company_map.items():
            current = latest_map.get(cid)
            past = yr_ago_map.get(cid)
            if current and past and float(past) > 0:
                ret = ((float(current) - float(past)) / float(past)) * 100
                items.append({
                    "symbol": info["symbol"],
                    "name": info["name"],
                    "return_pct": round(ret, 2),
                })
        result = compute_pareto_returns(items)

    log.info("insights_service.pareto", items=len(result["items"]))
    return ParetoResponse(
        analysis_type=result["analysis_type"],
        items=[ParetoItem(**i) for i in result["items"]],
        top_20_count=result["top_20_count"],
    )


# ── Asset Allocation ─────────────────────────────────────────────────────────


async def get_asset_allocation(
    age: int, db: AsyncSession
) -> AssetAllocationResponse:
    """110-age rule with current SBP rate context."""
    macro = await _get_latest_macro(db)
    sbp = float(macro["sbp_policy_rate"]) if macro["sbp_policy_rate"] else None
    result = compute_asset_allocation(age, sbp)
    return AssetAllocationResponse(**result)


# ── Valuation ────────────────────────────────────────────────────────────────


async def get_valuation_data(
    symbol: str, db: AsyncSession
) -> ValuationResponse | None:
    """Four-model valuation for a single company, targeting year-end 2026."""
    log = _log.bind(fn="get_valuation_data", symbol=symbol)

    # Get company
    co_result = await db.execute(
        select(Company.id, Company.name, Company.sector_id)
        .where(Company.symbol == symbol)
    )
    co_row = co_result.first()
    if co_row is None:
        log.info("insights_service.valuation.not_found")
        return None
    company_id, company_name, sector_id = co_row.id, co_row.name, co_row.sector_id

    # Latest annual fundamental
    af_result = await db.execute(
        select(AnnualFundamental)
        .where(AnnualFundamental.company_id == company_id)
        .order_by(AnnualFundamental.fiscal_year.desc())
        .limit(1)
    )
    af = af_result.scalar_one_or_none()
    if af is None:
        log.info("insights_service.valuation.no_fundamentals")
        return None

    # Current price
    current_close = await _get_latest_close(company_id, db)
    if current_close is None:
        log.info("insights_service.valuation.no_price")
        return None
    current_price = float(current_close)

    # Sector average PE and PB (latest fiscal year, filter outliers)
    sector_avg_pe = None
    sector_avg_pb = None
    if sector_id is not None:
        avg_result = await db.execute(
            select(
                func.avg(AnnualFundamental.pe_ratio).label("avg_pe"),
                func.avg(AnnualFundamental.pb_ratio).label("avg_pb"),
            )
            .join(Company, AnnualFundamental.company_id == Company.id)
            .where(
                actively_listed(),
                Company.sector_id == sector_id,
                AnnualFundamental.fiscal_year == af.fiscal_year,
                AnnualFundamental.pe_ratio > 0,
                AnnualFundamental.pe_ratio < 100,
                AnnualFundamental.pb_ratio > 0,
                AnnualFundamental.pb_ratio < 20,
            )
        )
        avg_row = avg_result.first()
        if avg_row:
            sector_avg_pe = float(avg_row.avg_pe) if avg_row.avg_pe else None
            sector_avg_pb = float(avg_row.avg_pb) if avg_row.avg_pb else None

    # Historical avg PE for this company (up to 5 years)
    recent_pe_sq = (
        select(AnnualFundamental.pe_ratio)
        .where(
            AnnualFundamental.company_id == company_id,
            AnnualFundamental.pe_ratio > 0,
        )
        .order_by(AnnualFundamental.fiscal_year.desc())
        .limit(5)
        .subquery()
    )
    hist_pe_result = await db.execute(
        select(func.avg(recent_pe_sq.c.pe_ratio))
    )
    hist_avg_pe = hist_pe_result.scalar_one_or_none()
    hist_avg_pe_f = float(hist_avg_pe) if hist_avg_pe else None

    # EPS CAGR (3yr)
    eps_cagr_3y = None
    af_all_result = await db.execute(
        select(AnnualFundamental.fiscal_year, AnnualFundamental.eps)
        .where(
            AnnualFundamental.company_id == company_id,
            AnnualFundamental.eps > 0,
        )
        .order_by(AnnualFundamental.fiscal_year.asc())
    )
    eps_rows = af_all_result.all()
    if len(eps_rows) >= 2:
        n = min(3, len(eps_rows) - 1)
        start_eps = float(eps_rows[-(n + 1)].eps)
        end_eps = float(eps_rows[-1].eps)
        eps_cagr_3y = compute_cagr(start_eps, end_eps, n)

    # SBP rate
    macro = await _get_latest_macro(db)
    sbp_rate = float(macro["sbp_policy_rate"]) if macro["sbp_policy_rate"] else 13.0

    # Compute all four models
    eps_val = float(af.eps) if af.eps else 0
    bvps_val = float(af.book_value_per_share) if af.book_value_per_share else 0
    dps_val = float(af.dps) if af.dps else 0

    pe_fair = compute_pe_fair_value(eps_val, sector_avg_pe) if sector_avg_pe else None
    pb_fair = compute_pb_fair_value(bvps_val, sector_avg_pb) if sector_avg_pb else None
    # Gordon Growth needs a meaningful dividend; skip if payout ratio < 5%
    has_meaningful_dividend = dps_val > 0 and eps_val > 0 and (dps_val / eps_val) >= 0.05
    gordon_fair = (
        compute_gordon_growth(dps_val, eps_cagr_3y, sbp_rate)
        if eps_cagr_3y is not None and has_meaningful_dividend
        else None
    )
    eps_proj_fair = (
        compute_eps_growth_projection(
            eps_val, eps_cagr_3y, _TARGET_DATE, hist_avg_pe_f
        )
        if eps_cagr_3y is not None and hist_avg_pe_f is not None
        else None
    )

    consensus = compute_valuation_consensus(
        pe_fair, pb_fair, gordon_fair, eps_proj_fair, current_price
    )

    # 6-month forward price target using EPS growth projection
    from datetime import timedelta
    target_6m = date.today() + timedelta(days=_6M_DAYS)
    price_target_6m = (
        compute_eps_growth_projection(eps_val, eps_cagr_3y, target_6m, hist_avg_pe_f)
        if eps_cagr_3y is not None and hist_avg_pe_f is not None
        else None
    )
    upside_6m_pct = (
        round(((price_target_6m - current_price) / current_price) * 100, 2)
        if price_target_6m is not None and current_price > 0
        else None
    )

    log.info("insights_service.valuation.computed", symbol=symbol,
             price_target_6m=price_target_6m)
    return ValuationResponse(
        symbol=symbol,
        name=company_name,
        current_price=current_price,
        models=[ValuationModel(**m) for m in consensus["models"]],
        consensus_low=consensus["consensus_low"],
        consensus_mid=consensus["consensus_mid"],
        consensus_high=consensus["consensus_high"],
        price_target_6m=price_target_6m,
        upside_6m_pct=upside_6m_pct,
    )


# ── Company list for selector ────────────────────────────────────────────────


async def get_company_list_for_selector(
    db: AsyncSession,
) -> list[dict[str, str]]:
    """Lightweight list of actively listed companies for dropdown selectors."""
    result = await db.execute(
        select(Company.symbol, Company.name)
        .where(actively_listed())
        .order_by(Company.symbol)
    )
    return [{"symbol": r.symbol, "name": r.name} for r in result.all()]


# ── Macro for insights ───────────────────────────────────────────────────────


async def get_macro_for_insights(db: AsyncSession) -> dict:
    """Latest macro snapshot for insights page."""
    return await _get_latest_macro(db)
