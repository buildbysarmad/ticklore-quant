"""Score service: loads market data from DB and calls analysis functions."""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone

import structlog
from sqlalchemy import and_, delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.composite import CompositeResult, aggregate_composite, rank_universe
from app.analysis.fundamental_bank import BankFundamentalScore, score_bank_universe
from app.analysis.fundamental_nonbank import FundamentalScore, score_universe
from app.analysis.technical import TechnicalSignal, compute_technical
from app.core.config import settings
from app.models.annual_fundamental import AnnualFundamental
from app.models.bank_metric import BankMetric
from app.models.company import Company, actively_listed
from app.models.composite_score import CompositeScore
from app.models.daily_price import DailyPrice
from app.models.macro_snapshot import MacroSnapshot

_log = structlog.get_logger(__name__)

_PRICE_LOOKBACK_ROWS: int = 300


async def compute_technical_for_symbol(
    symbol: str,
    db: AsyncSession,
) -> TechnicalSignal | None:
    """Load recent price history for *symbol* and compute its TechnicalSignal.

    Fetches the last 300 daily_price rows for the symbol (sorted ascending),
    converts them to a DataFrame, and delegates to compute_technical().

    Args:
        symbol: PSX ticker symbol (e.g. "ENGRO").
        db:     Async SQLAlchemy session (read-only; no writes performed here).

    Returns:
        TechnicalSignal on success, None if the company is not found or if
        there are fewer than 200 price rows available.
    """
    log = _log.bind(symbol=symbol)

    # 1. Resolve company
    company_result = await db.execute(
        select(Company).where(Company.symbol == symbol)
    )
    company: Company | None = company_result.scalar_one_or_none()
    if company is None:
        log.error("score_service.technical.company_not_found", symbol=symbol)
        return None

    # 2. Load last N price rows, sorted ascending so pandas-ta sees chronological order
    price_result = await db.execute(
        select(DailyPrice)
        .where(DailyPrice.company_id == company.id)
        .order_by(DailyPrice.date.desc())
        .limit(_PRICE_LOOKBACK_ROWS)
    )
    rows = price_result.scalars().all()

    if not rows:
        log.warning("score_service.technical.no_prices", symbol=symbol)
        return None

    log.info("score_service.technical.loaded_prices", symbol=symbol, rows=len(rows))

    # 3. Build DataFrame (rows are DESC from the query; reverse for ascending order)
    import pandas as pd

    prices_df = pd.DataFrame(
        [
            {
                "date": r.date,
                "open": float(r.open) if r.open is not None else None,
                "high": float(r.high) if r.high is not None else None,
                "low": float(r.low) if r.low is not None else None,
                "close": float(r.close),
                "volume": float(r.volume) if r.volume is not None else 0.0,
            }
            for r in reversed(rows)
        ]
    )

    # 4. Compute and return signal (no persistence — that happens in Phase 9)
    return compute_technical(prices_df, symbol)


async def run_fundamental_scoring(db: AsyncSession) -> list[FundamentalScore]:
    """Load latest annual fundamentals for active non-bank companies and score them.

    Fetches the most recent AnnualFundamental row per company using a grouped
    subquery (no in-Python filtering of all rows).  Delegates to score_universe()
    for pure-Python, percentile-rank-based scoring.

    Does not persist results — Phase 9 handles persistence.

    Args:
        db: Async SQLAlchemy session (read-only; no writes performed here).

    Returns:
        List of FundamentalScore objects sorted by fundamental_score descending,
        or an empty list if no active non-bank companies have fundamental data.
    """
    log = _log.bind(fn="run_fundamental_scoring")

    # 1. Load active non-bank companies with NORMAL listing status
    company_result = await db.execute(
        select(Company).where(
            actively_listed(),
            Company.is_bank.is_(False),
        )
    )
    companies = company_result.scalars().all()

    if not companies:
        log.warning("score_service.fundamental.no_companies")
        return []

    company_ids = [c.id for c in companies]
    company_meta: dict[int, tuple[str, int | None]] = {
        c.id: (c.symbol, c.sector_id) for c in companies
    }

    # 2. Subquery: max fiscal_year per company_id
    latest_fy_sq = (
        select(
            AnnualFundamental.company_id,
            func.max(AnnualFundamental.fiscal_year).label("max_fy"),
        )
        .where(AnnualFundamental.company_id.in_(company_ids))
        .group_by(AnnualFundamental.company_id)
        .subquery()
    )

    # 3. Join to fetch only the latest row per company
    fund_result = await db.execute(
        select(AnnualFundamental).join(
            latest_fy_sq,
            and_(
                AnnualFundamental.company_id == latest_fy_sq.c.company_id,
                AnnualFundamental.fiscal_year == latest_fy_sq.c.max_fy,
            ),
        )
    )
    fundamentals = fund_result.scalars().all()

    log.info(
        "score_service.fundamental.loaded",
        companies=len(companies),
        fundamentals_loaded=len(fundamentals),
    )

    if not fundamentals:
        log.warning("score_service.fundamental.no_fundamentals")
        return []

    return score_universe(list(fundamentals), company_metadata=company_meta)


async def run_bank_fundamental_scoring(
    db: AsyncSession,
) -> list[BankFundamentalScore]:
    """Load the latest bank metrics + annual fundamentals and score all bank companies.

    Fetches the most recent ``BankMetric`` row per bank company (via grouped
    subquery) and joins the corresponding ``AnnualFundamental`` row to supply
    valuation metrics (P/B, P/E, ROE, dividend yield) that are not present in
    the bank-specific tables.

    Merges the two row types into a single combined object that the bank scorer
    can consume via ``getattr()``.  Does not persist results — Phase 9 handles
    persistence.

    Args:
        db: Async SQLAlchemy session (read-only; no writes performed here).

    Returns:
        List of BankFundamentalScore objects sorted by fundamental_score descending,
        or an empty list if no active bank companies have metric data.
    """
    log = _log.bind(fn="run_bank_fundamental_scoring")

    # 1. Load active bank companies with NORMAL listing status
    bank_result = await db.execute(
        select(Company).where(
            actively_listed(),
            Company.is_bank.is_(True),
        )
    )
    banks = bank_result.scalars().all()

    if not banks:
        log.warning("score_service.bank.no_companies")
        return []

    bank_ids = [c.id for c in banks]
    company_meta: dict[int, tuple[str, int | None]] = {
        c.id: (c.symbol, c.sector_id) for c in banks
    }

    # 2. Subquery: latest fiscal_year per bank company in bank_metrics
    latest_bm_sq = (
        select(
            BankMetric.company_id,
            func.max(BankMetric.fiscal_year).label("max_fy"),
        )
        .where(BankMetric.company_id.in_(bank_ids))
        .group_by(BankMetric.company_id)
        .subquery()
    )

    # 3. Fetch latest BankMetric rows
    bm_result = await db.execute(
        select(BankMetric).join(
            latest_bm_sq,
            and_(
                BankMetric.company_id == latest_bm_sq.c.company_id,
                BankMetric.fiscal_year == latest_bm_sq.c.max_fy,
            ),
        )
    )
    bank_metrics = bm_result.scalars().all()

    if not bank_metrics:
        log.warning("score_service.bank.no_bank_metrics")
        return []

    # 4. Subquery: latest fiscal_year per bank company in annual_fundamentals
    latest_af_sq = (
        select(
            AnnualFundamental.company_id,
            func.max(AnnualFundamental.fiscal_year).label("max_fy"),
        )
        .where(AnnualFundamental.company_id.in_(bank_ids))
        .group_by(AnnualFundamental.company_id)
        .subquery()
    )

    af_result = await db.execute(
        select(AnnualFundamental).join(
            latest_af_sq,
            and_(
                AnnualFundamental.company_id == latest_af_sq.c.company_id,
                AnnualFundamental.fiscal_year == latest_af_sq.c.max_fy,
            ),
        )
    )
    annual_funds = af_result.scalars().all()
    af_map: dict[int, AnnualFundamental] = {af.company_id: af for af in annual_funds}

    # 5. Merge BankMetric + AnnualFundamental into a combined duck-typed object
    class _CombinedBankRecord:
        """Duck-typed object that merges BankMetric and AnnualFundamental fields."""

        def __init__(self, bm: BankMetric, af: AnnualFundamental | None) -> None:
            self.company_id: int = bm.company_id
            self.fiscal_year: int = bm.fiscal_year
            # BankMetric fields
            self.nim = bm.nim
            self.nii = bm.nii
            self.cost_to_income = bm.cost_to_income
            self.npl_ratio = bm.npl_ratio
            self.provision_coverage = bm.provision_coverage
            self.car = bm.car
            self.casa_ratio = bm.casa_ratio
            self.advances = bm.advances
            self.deposits = bm.deposits
            # AnnualFundamental fields (valuation / profitability)
            self.roe = af.roe if af else None
            self.pb_ratio = af.pb_ratio if af else None
            self.pe_ratio = af.pe_ratio if af else None
            self.dividend_yield = af.dividend_yield if af else None

    combined = [_CombinedBankRecord(bm, af_map.get(bm.company_id)) for bm in bank_metrics]

    log.info(
        "score_service.bank.loaded",
        banks=len(banks),
        bank_metrics_loaded=len(bank_metrics),
        annual_funds_loaded=len(annual_funds),
    )

    return score_bank_universe(combined, company_metadata=company_meta)


async def run_full_scoring(db: AsyncSession) -> list[CompositeResult]:
    """Run the complete three-layer scoring pipeline for the entire active universe.

    Orchestration steps:
      1. Load all active companies (non-bank and bank separately).
      2. Compute fundamental scores for both tracks.
      3. Compute TechnicalSignal for each company from price history.
      4. Load the latest MacroSnapshot.
      5. Call aggregate_composite() per company.
      6. Call rank_universe() to assign universe and sector ranks.
      7. Replace composite_scores for the UTC score day (full run is authoritative).

    scored_at is normalized to start-of-UTC-day. Repeated same-day runs replace
    the prior day's score set rather than leaving stale rows for gated-out names.

    Args:
        db: Async SQLAlchemy session (writes composite_scores rows).

    Returns:
        List of CompositeResult sorted by composite_score descending.
    """
    log = _log.bind(fn="run_full_scoring")
    start_ts = time.monotonic()

    # ── 1. Load all active companies with NORMAL listing status ───────────────
    all_companies_result = await db.execute(
        select(Company).where(actively_listed())
    )
    all_companies: list[Company] = list(all_companies_result.scalars().all())

    if not all_companies:
        log.warning("score_service.full_scoring.no_companies")
        return []

    company_map: dict[int, Company] = {c.id: c for c in all_companies}

    # ── 2. Fundamental scoring (non-bank and bank tracks) ─────────────────────
    nonbank_scores: list[FundamentalScore] = await run_fundamental_scoring(db)
    bank_scores: list[BankFundamentalScore] = await run_bank_fundamental_scoring(db)

    # Map company_id → fundamental score for O(1) lookup
    nonbank_by_cid: dict[int, FundamentalScore] = {s.company_id: s for s in nonbank_scores}
    bank_by_cid: dict[int, BankFundamentalScore] = {s.company_id: s for s in bank_scores}

    log.info(
        "score_service.full_scoring.fundamentals_loaded",
        nonbank_count=len(nonbank_scores),
        bank_count=len(bank_scores),
    )

    # ── 3. Technical signals (bulk-fetch prices, then compute per company) ────
    tech_by_symbol: dict[str, TechnicalSignal | None] = {}

    # Bulk-fetch the latest N price rows per company using a window function.
    # This replaces the N+1 loop that ran one query per company.
    import pandas as pd
    from sqlalchemy import literal_column
    from sqlalchemy.orm import aliased

    all_company_ids = [c.id for c in all_companies]
    cid_to_symbol = {c.id: c.symbol for c in all_companies}

    row_num = func.row_number().over(
        partition_by=DailyPrice.company_id,
        order_by=DailyPrice.date.desc(),
    ).label("rn")

    price_sub = (
        select(DailyPrice, row_num)
        .where(DailyPrice.company_id.in_(all_company_ids))
        .subquery()
    )
    price_alias = aliased(DailyPrice, price_sub)

    price_result = await db.execute(
        select(price_alias).where(price_sub.c.rn <= _PRICE_LOOKBACK_ROWS)
    )
    all_prices = price_result.scalars().all()

    # Group by company_id
    from collections import defaultdict
    prices_by_cid: dict[int, list] = defaultdict(list)
    for p in all_prices:
        prices_by_cid[p.company_id].append(p)

    log.info(
        "score_service.full_scoring.prices_bulk_loaded",
        total_rows=len(all_prices),
        companies_with_prices=len(prices_by_cid),
    )

    # ── Illiquidity filter: exclude companies with no trade in the last N sessions.
    # "Sessions" = PSX trading days; approximated as calendar days * 1.5 to
    # account for weekends and holidays.  Companies absent from the price table
    # entirely are not excluded here (they may have no price history yet).
    illiquid_threshold_days = settings.ILLIQUID_SESSIONS_THRESHOLD * 2  # calendar-day proxy
    universe_latest_date: date | None = None
    for rows in prices_by_cid.values():
        if rows:
            d = max(r.date for r in rows)
            if universe_latest_date is None or d > universe_latest_date:
                universe_latest_date = d

    illiquid_symbols: set[str] = set()
    if universe_latest_date is not None:
        cutoff = universe_latest_date - timedelta(days=illiquid_threshold_days)
        for cid, rows in prices_by_cid.items():
            if rows:
                company_latest_date = max(r.date for r in rows)
                if company_latest_date < cutoff:
                    sym = cid_to_symbol.get(cid, str(cid))
                    illiquid_symbols.add(sym)
                    log.warning(
                        "score_service.illiquid_excluded",
                        symbol=sym,
                        latest_price_date=str(company_latest_date),
                        universe_latest_date=str(universe_latest_date),
                        threshold_days=illiquid_threshold_days,
                    )

    if illiquid_symbols:
        all_companies = [c for c in all_companies if c.symbol not in illiquid_symbols]
        log.info(
            "score_service.illiquid_filter_applied",
            excluded=len(illiquid_symbols),
            remaining=len(all_companies),
        )

    for company in all_companies:
        rows = prices_by_cid.get(company.id, [])
        if not rows:
            tech_by_symbol[company.symbol] = None
            continue

        try:
            prices_df = pd.DataFrame(
                [
                    {
                        "date": r.date,
                        "open": float(r.open) if r.open is not None else None,
                        "high": float(r.high) if r.high is not None else None,
                        "low": float(r.low) if r.low is not None else None,
                        "close": float(r.close),
                        "volume": float(r.volume) if r.volume is not None else 0.0,
                    }
                    for r in sorted(rows, key=lambda r: r.date)
                ]
            )
            tech_by_symbol[company.symbol] = compute_technical(prices_df, company.symbol)
        except Exception as exc:
            log.warning(
                "score_service.full_scoring.tech_error",
                symbol=company.symbol,
                error=str(exc),
            )
            tech_by_symbol[company.symbol] = None

    # ── 4. Latest macro snapshot ───────────────────────────────────────────────
    macro_result = await db.execute(
        select(MacroSnapshot).order_by(MacroSnapshot.snapshot_date.desc()).limit(1)
    )
    macro: MacroSnapshot | None = macro_result.scalar_one_or_none()

    # ── 5. Aggregate composite per company ─────────────────────────────────────
    composite_results: list[CompositeResult] = []

    for company in all_companies:
        tech_sig = tech_by_symbol.get(company.symbol)

        if company.is_bank and company.id in bank_by_cid:
            fund = bank_by_cid[company.id]
            result = aggregate_composite(
                fund,
                tech_sig,
                macro,
                is_bank=True,
                sector_id=company.sector_id,
            )
        elif not company.is_bank and company.id in nonbank_by_cid:
            fund = nonbank_by_cid[company.id]
            result = aggregate_composite(
                fund,
                tech_sig,
                macro,
                is_bank=False,
                sector_id=company.sector_id,
            )
        else:
            log.debug(
                "score_service.full_scoring.no_fundamentals",
                symbol=company.symbol,
                is_bank=company.is_bank,
            )
            continue

        composite_results.append(result)

    # ── 6. Universe and sector ranking ─────────────────────────────────────────
    composite_results = rank_universe(composite_results)

    # ── 7. Bulk upsert to composite_scores ────────────────────────────────────
    # Normalize scored_at to start of UTC day so same-day runs are idempotent.
    now_utc = datetime.now(timezone.utc)
    score_day = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)

    await db.execute(delete(CompositeScore).where(CompositeScore.scored_at == score_day))

    rows = [
        {
            "company_id": r.company_id,
            "scored_at": score_day,
            "fiscal_year": r.fiscal_year,
            "quality_score": r.quality_score,
            "valuation_score": r.valuation_score,
            "growth_score": r.growth_score,
            "health_score": r.health_score,
            "profitability_score": r.profitability_score,
            "asset_quality_score": r.asset_quality_score,
            "capital_score": r.capital_score,
            "technical_score": r.technical_score,
            "macro_adjustment": r.macro_adjustment,
            "composite_score": r.composite_score,
            "signal": r.signal,
            "signal_strength": r.signal_strength,
            "universe_rank": r.universe_rank,
            "sector_rank": r.sector_rank,
            "sbp_policy_rate": r.sbp_policy_rate,
            "data_quality_score": r.data_quality_score,
            "pillar_coverage": r.pillar_coverage or None,
            "confidence": r.confidence,
        }
        for r in composite_results
    ]

    if rows:
        stmt = pg_insert(CompositeScore).values(rows)
        update_cols = {
            col: stmt.excluded[col]
            for col in [
                "fiscal_year",
                "quality_score",
                "valuation_score",
                "growth_score",
                "health_score",
                "profitability_score",
                "asset_quality_score",
                "capital_score",
                "technical_score",
                "macro_adjustment",
                "composite_score",
                "signal",
                "signal_strength",
                "universe_rank",
                "sector_rank",
                "sbp_policy_rate",
                "data_quality_score",
                "pillar_coverage",
                "confidence",
            ]
        }
        stmt = stmt.on_conflict_do_update(
            constraint="uq_composite_scores_company_scored_at",
            set_=update_cols,
        )
        await db.execute(stmt)
        await db.flush()

    buys = sum(1 for r in composite_results if r.signal == "BUY")
    holds = sum(1 for r in composite_results if r.signal == "HOLD")
    sells = sum(1 for r in composite_results if r.signal == "SELL")
    duration = round(time.monotonic() - start_ts, 2)

    log.info(
        "score_service.full_scoring.complete",
        total_scored=len(composite_results),
        buys=buys,
        holds=holds,
        sells=sells,
        duration_seconds=duration,
    )

    return composite_results
