#!/usr/bin/env python
"""Force a full scoring run (or single-symbol) and print a summary table.

Runs the complete composite scoring pipeline: fundamentals + technicals + macro.
Results are persisted to composite_scores unless --dry-run is specified.

Usage:
    python scripts/force_rescore.py
    python scripts/force_rescore.py --symbol ENGRO
    python scripts/force_rescore.py --dry-run
    python scripts/force_rescore.py --symbol ENGRO --dry-run
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

# Make the project root importable when running the script directly.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import structlog
from sqlalchemy import and_, func, select

from app.analysis.composite import CompositeResult, aggregate_composite, rank_universe
from app.core.config import settings
from app.core.db import async_session_factory, engine
from app.core.logging import configure_logging
from app.models.annual_fundamental import AnnualFundamental
from app.models.bank_metric import BankMetric
from app.models.company import Company, actively_listed
from app.models.macro_snapshot import MacroSnapshot
from app.services.score_service import (
    compute_technical_for_symbol,
    run_bank_fundamental_scoring,
    run_fundamental_scoring,
    run_full_scoring,
)

_log = structlog.get_logger(__name__)


def _print_summary(results: list[CompositeResult], dry_run: bool) -> None:
    """Print a formatted summary table to stdout."""
    if not results:
        print("No results to display.")
        return

    header = (
        f"{'#':>4}  {'Symbol':<12}  {'FY':>4}  {'Composite':>9}  "
        f"{'Signal':<6}  {'Strength':<8}  {'Tech':>5}  {'MacroAdj':>8}"
    )
    separator = "-" * len(header)
    dry_tag = " [DRY RUN — not persisted]" if dry_run else ""

    print(f"\nComposite Scoring Results{dry_tag}")
    print(separator)
    print(header)
    print(separator)

    for r in results:
        tech_str = f"{r.technical_score:.1f}" if r.technical_score is not None else "  N/A"
        print(
            f"{r.universe_rank:>4}  {r.symbol:<12}  {r.fiscal_year:>4}  "
            f"{r.composite_score:>9.2f}  {r.signal:<6}  {r.signal_strength:<8}  "
            f"{tech_str:>5}  {r.macro_adjustment:>8.2f}"
        )

    print(separator)
    buys = sum(1 for r in results if r.signal == "BUY")
    holds = sum(1 for r in results if r.signal == "HOLD")
    sells = sum(1 for r in results if r.signal == "SELL")
    print(f"Total: {len(results)}  |  BUY: {buys}  HOLD: {holds}  SELL: {sells}")
    print()


async def _score_single_symbol(symbol: str, dry_run: bool) -> list[CompositeResult]:
    """Score one symbol and return the result."""
    async with async_session_factory() as db:
        # Resolve company
        company_result = await db.execute(
            select(Company).where(Company.symbol == symbol)
        )
        company: Company | None = company_result.scalar_one_or_none()
        if company is None:
            print(f"ERROR: Symbol '{symbol}' not found in database.", file=sys.stderr)
            return []

        # Load fundamentals for this company only (using universe functions for
        # proper percentile context — single company always gets 50th percentile)
        if company.is_bank:
            bank_scores = await run_bank_fundamental_scoring(db)
            fund = next((s for s in bank_scores if s.company_id == company.id), None)
        else:
            nonbank_scores = await run_fundamental_scoring(db)
            fund = next((s for s in nonbank_scores if s.company_id == company.id), None)

        if fund is None:
            print(
                f"ERROR: No fundamental data found for '{symbol}'.",
                file=sys.stderr,
            )
            return []

        # Technical signal
        try:
            tech_sig = await compute_technical_for_symbol(symbol, db)
        except Exception as exc:
            _log.warning("force_rescore.tech_error", symbol=symbol, error=str(exc))
            tech_sig = None

        # Latest macro
        macro_result = await db.execute(
            select(MacroSnapshot).order_by(MacroSnapshot.snapshot_date.desc()).limit(1)
        )
        macro: MacroSnapshot | None = macro_result.scalar_one_or_none()

        result = aggregate_composite(
            fund,
            tech_sig,
            macro,
            is_bank=company.is_bank,
            sector_id=company.sector_id,
        )
        results = rank_universe([result])

        if not dry_run:
            from datetime import datetime, timezone

            from sqlalchemy.dialects.postgresql import insert as pg_insert

            from app.models.composite_score import CompositeScore

            score_day = datetime.now(timezone.utc).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            r = results[0]
            row = {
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
            }
            stmt = pg_insert(CompositeScore).values([row])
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
                ]
            }
            stmt = stmt.on_conflict_do_update(
                constraint="uq_composite_scores_company_scored_at",
                set_=update_cols,
            )
            await db.execute(stmt)
            await db.commit()

        return results


async def _run(symbol: str | None, dry_run: bool) -> None:
    if symbol is not None:
        results = await _score_single_symbol(symbol, dry_run=dry_run)
    else:
        if dry_run:
            # In dry-run mode, compute full scoring but skip persistence.
            # We replicate run_full_scoring logic without the DB write.
            async with async_session_factory() as db:
                nonbank_scores = await run_fundamental_scoring(db)
                bank_scores = await run_bank_fundamental_scoring(db)

                nonbank_by_cid = {s.company_id: s for s in nonbank_scores}
                bank_by_cid = {s.company_id: s for s in bank_scores}

                companies_result = await db.execute(
                    select(Company).where(actively_listed())
                )
                companies = list(companies_result.scalars().all())

                macro_result = await db.execute(
                    select(MacroSnapshot)
                    .order_by(MacroSnapshot.snapshot_date.desc())
                    .limit(1)
                )
                macro: MacroSnapshot | None = macro_result.scalar_one_or_none()

                results: list[CompositeResult] = []
                for company in companies:
                    try:
                        tech_sig = await compute_technical_for_symbol(company.symbol, db)
                    except Exception as exc:
                        _log.warning(
                            "force_rescore.tech_error",
                            symbol=company.symbol,
                            error=str(exc),
                        )
                        tech_sig = None

                    if company.is_bank and company.id in bank_by_cid:
                        fund = bank_by_cid[company.id]
                        r = aggregate_composite(
                            fund, tech_sig, macro, is_bank=True, sector_id=company.sector_id
                        )
                    elif not company.is_bank and company.id in nonbank_by_cid:
                        fund = nonbank_by_cid[company.id]
                        r = aggregate_composite(
                            fund, tech_sig, macro, is_bank=False, sector_id=company.sector_id
                        )
                    else:
                        continue

                    results.append(r)

                results = rank_universe(results)
        else:
            async with async_session_factory() as db:
                results = await run_full_scoring(db)
                await db.commit()

    _print_summary(results, dry_run=dry_run)
    await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Force a composite scoring run and print a summary table."
    )
    parser.add_argument(
        "--symbol",
        metavar="SYMBOL",
        help="Score a single PSX ticker symbol instead of the full universe.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute scores but do not write to the database.",
    )
    args = parser.parse_args()

    configure_logging(
        log_level=settings.LOG_LEVEL,
        log_format=settings.LOG_FORMAT,
    )

    asyncio.run(_run(symbol=args.symbol, dry_run=args.dry_run))


if __name__ == "__main__":
    main()
