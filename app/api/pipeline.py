"""Pipeline trigger endpoints — manual data fetch/score controls with live progress."""

from __future__ import annotations

import asyncio
import re
import uuid
from collections import OrderedDict
from datetime import datetime, timezone

import httpx
import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import async_session_factory, get_session
from app.core.templates import templates
from app.models.annual_fundamental import AnnualFundamental
from app.core.constants import SHELL_SYMBOL_DENYLIST
from app.models.company import Company, LISTING_STATUS_DELISTED, LISTING_STATUS_NORMAL, actively_listed
from app.services.company_hygiene_service import run_company_hygiene
from app.models.composite_score import CompositeScore
from app.models.daily_price import DailyPrice
from app.models.macro_snapshot import MacroSnapshot
from app.models.sector import Sector

router = APIRouter(prefix="/pipeline", tags=["pipeline"])
_log = structlog.get_logger(__name__)

_PSX_SYMBOLS_URL = "https://dps.psx.com.pk/symbols"
_PSX_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; Ticklore/1.0)",
    "Accept": "application/json",
}


def _slugify(name: str) -> str:
    """'Oil & Gas Exploration' -> 'oil-and-gas-exploration'"""
    s = name.lower().replace("&", "and")
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")


def _company_upsert_values(
    symbol: str,
    name: str,
    sector_id: int | None,
    today,
) -> dict:
    if symbol in SHELL_SYMBOL_DENYLIST:
        return {
            "symbol": symbol,
            "name": name,
            "sector_id": sector_id,
            "is_bank": False,
            "is_active": False,
            "listing_status": LISTING_STATUS_DELISTED,
            "listing_status_as_of": today,
        }
    return {
        "symbol": symbol,
        "name": name,
        "sector_id": sector_id,
        "is_bank": False,
        "is_active": True,
        "listing_status": LISTING_STATUS_NORMAL,
        "listing_status_as_of": today,
    }


def _company_upsert_update(symbol: str, name: str, sector_id: int | None, today) -> dict:
    base = {"name": name, "sector_id": sector_id}
    if symbol not in SHELL_SYMBOL_DENYLIST:
        base.update(
            {
                "is_active": True,
                "listing_status": LISTING_STATUS_NORMAL,
                "listing_status_as_of": today,
            }
        )
    return base


# ---------------------------------------------------------------------------
# In-memory job store  (last _MAX_JOBS jobs kept)
# ---------------------------------------------------------------------------

_MAX_JOBS = 50
_jobs: OrderedDict[str, dict] = OrderedDict()


def _new_job(name: str) -> str:
    job_id = str(uuid.uuid4())
    _jobs[job_id] = {
        "id": job_id,
        "name": name,
        "status": "running",
        "logs": [],
        "started_at": datetime.now(timezone.utc),
        "finished_at": None,
    }
    # evict oldest if over limit
    while len(_jobs) > _MAX_JOBS:
        _jobs.popitem(last=False)
    return job_id


def _append(job_id: str, msg: str) -> None:
    if job_id in _jobs:
        ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
        _jobs[job_id]["logs"].append(f"[{ts}] {msg}")


def _finish(job_id: str, *, success: bool = True) -> None:
    if job_id in _jobs:
        _jobs[job_id]["status"] = "done" if success else "failed"
        _jobs[job_id]["finished_at"] = datetime.now(timezone.utc)


def _elapsed(job: dict) -> str:
    end = job["finished_at"] or datetime.now(timezone.utc)
    secs = int((end - job["started_at"]).total_seconds())
    if secs < 60:
        return f"{secs}s"
    return f"{secs // 60}m {secs % 60}s"


def _poll_div(job_id: str) -> str:
    """Return an HTMX polling div that self-replaces every 2s."""
    return (
        f'<div id="job-{job_id}" '
        f'hx-get="/analyzer/pipeline/job/{job_id}/log" '
        f'hx-trigger="every 2s" '
        f'hx-swap="outerHTML">'
        f'<p style="color:var(--hold);font-size:12px;margin:4px 0;">&#9679; Starting…</p>'
        f"</div>"
    )


# ---------------------------------------------------------------------------
# Status endpoint
# ---------------------------------------------------------------------------


@router.get("/status")
async def pipeline_status(db: AsyncSession = Depends(get_session)) -> dict:
    from app.models.quarterly_fundamental import QuarterlyFundamental
    from app.services import report_service

    async def count(model) -> int:
        r = await db.execute(select(func.count()).select_from(model))
        return int(r.scalar_one() or 0)

    latest_macro = (
        await db.execute(
            select(MacroSnapshot.snapshot_date)
            .order_by(MacroSnapshot.snapshot_date.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    latest_score = (
        await db.execute(
            select(CompositeScore.scored_at).order_by(CompositeScore.scored_at.desc()).limit(1)
        )
    ).scalar_one_or_none()

    companies_listed = int(
        (
            await db.execute(
                select(func.count()).select_from(Company).where(actively_listed())
            )
        ).scalar_one()
        or 0
    )

    return {
        "companies": companies_listed,
        "daily_prices": await count(DailyPrice),
        "annual_fundamentals": await count(AnnualFundamental),
        "quarterly_fundamentals": await count(QuarterlyFundamental),
        "macro_snapshots": await count(MacroSnapshot),
        "composite_scores": await report_service.get_scored_companies_count(db),
        "latest_macro_date": str(latest_macro) if latest_macro else None,
        "latest_score_at": latest_score.isoformat() if latest_score else None,
    }


# ---------------------------------------------------------------------------
# Job log partial endpoint
# ---------------------------------------------------------------------------


@router.get("/job/{job_id}/log", response_class=HTMLResponse)
async def job_log(job_id: str, request: Request) -> HTMLResponse:
    job = _jobs.get(job_id)
    if not job:
        return HTMLResponse(
            f'<div id="job-{job_id}" style="color:var(--sell);font-size:12px;">Job not found.</div>'
        )
    return templates.TemplateResponse(
        request=request,
        name="partials/job_log.html",
        context={"job": job, "job_id": job_id, "elapsed": _elapsed(job)},
    )


def _last_log_line(job: dict) -> str | None:
    for line in reversed(job.get("logs") or []):
        if line and str(line).strip():
            return str(line)
    return None


@router.get("/job/{job_id}")
async def job_status(job_id: str) -> dict:
    """JSON job status for Ticklore Refresh All polling."""
    job = _jobs.get(job_id)
    if not job:
        return JSONResponse(
            status_code=404,
            content={"id": job_id, "status": "not_found"},
        )
    return {
        "id": job["id"],
        "name": job["name"],
        "status": job["status"],
        "elapsed": _elapsed(job),
        "log_count": len(job.get("logs") or []),
        "last_log": _last_log_line(job),
    }


# ---------------------------------------------------------------------------
# Background job implementations
# ---------------------------------------------------------------------------


async def _bg_macro(job_id: str, *, skip_if_fresh_today: bool = False) -> None:
    try:
        from app.services.ingest import ingest_macro
        from app.services.pipeline_freshness import is_macro_fresh_today

        if skip_if_fresh_today:
            async with async_session_factory() as db:
                if await is_macro_fresh_today(db):
                    _append(job_id, "Macro already fetched today — skipping.")
                    _finish(job_id)
                    return

        _append(job_id, "Fetching SBP policy rate…")
        _append(job_id, "Fetching CPI data…")
        _append(job_id, "Fetching PKR/USD rate…")

        async with async_session_factory() as db:
            await ingest_macro(db)
            await db.commit()

        _append(job_id, "Macro snapshot saved to database.")
        _finish(job_id)
    except Exception as exc:
        _append(job_id, f"ERROR: {exc}")
        _finish(job_id, success=False)
        _log.error("pipeline.macro.failed", error=str(exc))


async def _bg_prices(job_id: str, *, skip_if_fresh_today: bool = False) -> None:
    try:
        from app.core.market_hours import is_psx_market_open
        from app.scrapers.psx_prices import PsxPriceFetcher
        from app.services.ingest import ingest_prices
        from app.services.pipeline_freshness import is_prices_fresh_today

        if is_psx_market_open():
            _append(
                job_id,
                "PSX market open — deferring EOD price fetch until after close.",
            )
            _finish(job_id)
            return

        if skip_if_fresh_today:
            async with async_session_factory() as db:
                if await is_prices_fresh_today(db):
                    _append(job_id, "Prices already up to date for today — skipping.")
                    _finish(job_id)
                    return

        _append(job_id, "Loading active companies…")
        async with async_session_factory() as db:
            result = await db.execute(
                select(Company).where(actively_listed()).order_by(Company.symbol)
            )
            companies = result.scalars().all()

        total = len(companies)
        _append(job_id, f"Found {total} actively listed companies. Starting price fetch…")

        fetcher = PsxPriceFetcher()
        total_new = 0

        for i, company in enumerate(companies, 1):
            try:
                async with async_session_factory() as db:
                    async with db.begin():
                        stats = await ingest_prices(company.symbol, db, fetcher=fetcher)
                new = stats["new_rows"]
                total_new += new
                if new > 0:
                    _append(job_id, f"[{i}/{total}] {company.symbol} — {new} new rows")
                else:
                    _append(job_id, f"[{i}/{total}] {company.symbol} — up to date")
            except Exception as exc:
                _append(job_id, f"[{i}/{total}] {company.symbol} — ERROR: {exc}")

            if i < total:
                await asyncio.sleep(0.5)

        _append(job_id, f"Done. {total_new:,} total rows inserted across {total} companies.")
        _finish(job_id)
    except Exception as exc:
        _append(job_id, f"FATAL: {exc}")
        _finish(job_id, success=False)
        _log.error("pipeline.prices.failed", error=str(exc))


async def _bg_fundamentals(
    job_id: str,
    *,
    force: bool = True,
    skip_if_fresh_today: bool = False,
) -> None:
    try:
        from app.core.config import settings
        from app.core.market_hours import is_psx_market_open
        from app.scrapers.pkfinance import PkfinanceScraper
        from app.services.ingest import (
            ingest_company_fundamentals,
            ingest_company_quarterly,
        )
        from app.services.pipeline_freshness import (
            company_fundamentals_scraped_today,
            is_fundamentals_fresh_within,
        )

        if is_psx_market_open():
            _append(
                job_id,
                "PSX market open — deferring pkfinance scrape until after close.",
            )
            _finish(job_id)
            return

        if skip_if_fresh_today:
            async with async_session_factory() as db:
                if await is_fundamentals_fresh_within(db):
                    _append(
                        job_id,
                        f"Fundamentals fresh within {settings.FUNDAMENTALS_REFRESH_DAYS}d "
                        "— skipping pkfinance run.",
                    )
                    _finish(job_id)
                    return

        _append(job_id, "Authenticating with pkfinance.info…")
        scraper = PkfinanceScraper()
        await scraper.login()
        _append(job_id, "Login successful.")

        _append(job_id, "Loading actively listed companies…")
        async with async_session_factory() as db:
            result = await db.execute(
                select(Company).where(actively_listed()).order_by(Company.symbol)
            )
            companies = result.scalars().all()

        total = len(companies)
        mode = "Force refresh enabled" if force else "Freshness window respected"
        _append(
            job_id,
            f"Found {total} actively listed companies. {mode}. "
            f"Rate limit: {settings.SCRAPER_RATE_LIMIT_SECONDS}s between requests.",
        )

        upserted_n = skipped_n = empty_n = error_n = skipped_today_n = 0
        for i, company in enumerate(companies, 1):
            try:
                if skip_if_fresh_today:
                    async with async_session_factory() as db:
                        if await company_fundamentals_scraped_today(db, company.id):
                            skipped_today_n += 1
                            _append(
                                job_id,
                                f"[{i}/{total}] {company.symbol} — skipped (scraped today)",
                            )
                            continue

                async with async_session_factory() as db:
                    async with db.begin():
                        outcome = await ingest_company_fundamentals(
                            company.symbol, db, scraper=scraper, force=force
                        )
                try:
                    async with async_session_factory() as db:
                        async with db.begin():
                            q_outcome = await ingest_company_quarterly(
                                company.symbol, db, scraper=scraper, force=force
                            )
                except Exception as exc:
                    q_outcome = None
                    _append(job_id, f"[{i}/{total}] {company.symbol} — quarterly ERROR: {exc}")
                if outcome.status == "upserted":
                    upserted_n += 1
                    q_note = (
                        f", {q_outcome.upserted} quarter(s)"
                        if q_outcome is not None and q_outcome.status == "upserted"
                        else ""
                    )
                    _append(
                        job_id,
                        f"[{i}/{total}] {company.symbol} — {outcome.upserted} year(s) upserted{q_note}",
                    )
                elif outcome.status == "skipped_fresh":
                    skipped_n += 1
                    _append(
                        job_id,
                        f"[{i}/{total}] {company.symbol} — skipped (fresh within 90 days)",
                    )
                else:
                    empty_n += 1
                    _append(
                        job_id,
                        f"[{i}/{total}] {company.symbol} — no fundamentals table on pkfinance",
                    )
            except Exception as exc:
                error_n += 1
                _append(job_id, f"[{i}/{total}] {company.symbol} — ERROR: {exc}")

            if i < total:
                await asyncio.sleep(settings.SCRAPER_RATE_LIMIT_SECONDS)

        _append(
            job_id,
            f"Done. Processed {total} companies "
            f"(upserted={upserted_n}, no_data={empty_n}, errors={error_n}, "
            f"skipped={skipped_n}, skipped_today={skipped_today_n}).",
        )
        _finish(job_id)
    except Exception as exc:
        _append(job_id, f"FATAL: {exc}")
        _finish(job_id, success=False)
        _log.error("pipeline.fundamentals.failed", error=str(exc))


async def _bg_fundamentals_soft(job_id: str) -> None:
    """Same as fundamentals, but skip symbols still inside the freshness window."""
    await _bg_fundamentals(job_id, force=False)


async def _bg_rescore(job_id: str, *, skip_if_fresh_today: bool = False) -> None:
    try:
        from app.services.pipeline_freshness import is_scores_fresh_today
        from app.services.score_service import run_full_scoring

        if skip_if_fresh_today:
            async with async_session_factory() as db:
                if await is_scores_fresh_today(db):
                    _append(job_id, "Scores already computed today — skipping.")
                    _finish(job_id)
                    return

        _append(job_id, "Loading fundamental scores…")
        async with async_session_factory() as db:
            _append(job_id, "Running composite scoring engine…")
            results = await run_full_scoring(db)
            await db.commit()

        buys = sum(1 for r in results if r.signal == "BUY")
        holds = sum(1 for r in results if r.signal == "HOLD")
        sells = sum(1 for r in results if r.signal == "SELL")
        _append(job_id, f"Scored {len(results)} companies.")
        _append(job_id, f"BUY: {buys}  HOLD: {holds}  SELL: {sells}")
        _finish(job_id)
    except Exception as exc:
        _append(job_id, f"FATAL: {exc}")
        _finish(job_id, success=False)
        _log.error("pipeline.rescore.failed", error=str(exc))


async def _bg_sync_companies(job_id: str) -> None:
    try:
        _append(job_id, "Fetching PSX symbols...")
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.get(_PSX_SYMBOLS_URL, headers=_PSX_HEADERS)
                resp.raise_for_status()
                raw: list[dict] = resp.json()
        except httpx.HTTPError as exc:
            async with async_session_factory() as db:
                listed = int(
                    (
                        await db.execute(
                            select(func.count()).select_from(Company).where(actively_listed())
                        )
                    ).scalar_one()
                    or 0
                )
            if listed >= 10:
                _append(
                    job_id,
                    f"PSX symbols unreachable ({exc}) — skipping sync "
                    f"({listed} actively listed companies already in DB).",
                )
                _finish(job_id)
                return
            _append(job_id, f"FATAL: {exc}")
            _finish(job_id, success=False)
            _log.error("pipeline.sync_companies.failed", error=str(exc))
            return

        # Keep equities + ETFs; drop debt instruments
        symbols = [s for s in raw if not s.get("isDebt", False)]
        etfs = sum(1 for s in symbols if s.get("isETF", False))
        _append(
            job_id,
            f"Fetched {len(symbols)} symbols ({len(symbols) - etfs} equities, "
            f"{etfs} ETFs — {len(raw) - len(symbols)} debt filtered)",
        )

        if len(symbols) < 10:
            _append(job_id, "ERROR: Too few symbols returned — aborting to protect database")
            _finish(job_id, success=False)
            return

        sector_names: set[str] = {s["sectorName"] for s in symbols if s.get("sectorName")}

        _append(job_id, f"Upserting {len(sector_names)} sectors...")

        async with async_session_factory() as db:
            async with db.begin():
                # 1. Upsert sectors
                for sector_name in sector_names:
                    stmt = (
                        pg_insert(Sector)
                        .values(
                            name=sector_name,
                            slug=_slugify(sector_name),
                        )
                        .on_conflict_do_nothing(index_elements=["slug"])
                    )
                    await db.execute(stmt)

                # 2. Build slug -> id map
                result = await db.execute(select(Sector))
                sector_map: dict[str, int] = {s.slug: s.id for s in result.scalars().all()}

                # 3. Snapshot existing and currently-active symbols before upserts
                existing_result = await db.execute(select(Company.symbol))
                existing_symbols: set[str] = {row[0] for row in existing_result.all()}

                active_before_result = await db.execute(
                    select(Company.symbol).where(Company.is_active.is_(True))
                )
                active_before: set[str] = {row[0] for row in active_before_result.all()}

                # 4. Upsert companies — never overwrite is_bank
                active_symbols: set[str] = set()
                new_count = 0
                updated_count = 0

                for sym_data in symbols:
                    symbol = sym_data["symbol"].strip().upper()
                    name = sym_data.get("name") or ""
                    sector_name = sym_data.get("sectorName")
                    sector_id = sector_map.get(_slugify(sector_name)) if sector_name else None
                    active_symbols.add(symbol)

                    from datetime import date as _date
                    today = _date.today()
                    stmt = (
                        pg_insert(Company)
                        .values(**_company_upsert_values(symbol, name, sector_id, today))
                        .on_conflict_do_update(
                            index_elements=["symbol"],
                            set_=_company_upsert_update(symbol, name, sector_id, today),
                        )
                    )
                    await db.execute(stmt)

                    if symbol in existing_symbols:
                        updated_count += 1
                    else:
                        new_count += 1

                _append(
                    job_id,
                    f"Syncing {len(symbols)} companies... "
                    f"New: {new_count}  Updated: {updated_count}",
                )

                # 5. Deactivate delisted: were active before, not in PSX feed now
                delisted = active_before - active_symbols
                if delisted:
                    from app.models.company import LISTING_STATUS_DELISTED
                    await db.execute(
                        update(Company)
                        .where(Company.symbol.in_(list(delisted)))
                        .values(is_active=False, listing_status=LISTING_STATUS_DELISTED, listing_status_as_of=today)
                    )
                    _append(
                        job_id,
                        f"Deactivated {len(delisted)} delisted: {', '.join(sorted(delisted))}",
                    )
                else:
                    _append(job_id, "No delistings detected.")

                hygiene = await run_company_hygiene(db)
                deactivated = hygiene.get("deactivated_symbols", [])
                if deactivated:
                    _append(
                        job_id,
                        f"Hygiene deactivated {len(deactivated)}: "
                        f"{', '.join(deactivated)}",
                    )
                _append(
                    job_id,
                    f"Purged {hygiene.get('scores_purged', 0)} stale scores; "
                    f"removed {hygiene.get('watchlist_pruned', 0)} watchlist rows",
                )

        _append(job_id, f"Done. {len(active_symbols)} active companies in database.")
        _finish(job_id)

    except Exception as exc:
        _append(job_id, f"FATAL: {exc}")
        _finish(job_id, success=False)
        _log.error("pipeline.sync_companies.failed", error=str(exc))


async def _bg_bank_pdfs(job_id: str) -> None:
    """Discover bank annual-report PDFs, extract metrics, upsert bank_metrics."""
    try:
        from app.services.bank_pdf_pipeline import run_bank_pdf_pipeline

        _append(job_id, "Discovering bank annual report PDFs on PSX…")
        async with async_session_factory() as db:
            discovery, extraction = await run_bank_pdf_pipeline(db)
            await db.commit()

        _append(
            job_id,
            f"Discovery: {discovery.queued} job(s) queued across "
            f"{discovery.banks_checked} banks "
            f"({discovery.already_done} already done, "
            f"{discovery.no_listings} with no PDFs, {discovery.errors} errors).",
        )
        _append(
            job_id,
            f"Extraction: {extraction.succeeded} succeeded, "
            f"{extraction.failed} failed, {extraction.skipped} skipped "
            f"({extraction.processed} processed).",
        )
        _finish(job_id)
    except Exception as exc:
        _append(job_id, f"FATAL: {exc}")
        _finish(job_id, success=False)
        _log.error("pipeline.bank_pdfs.failed", error=str(exc))


# ---------------------------------------------------------------------------
# Full external refresh (JSON — used by Ticklore Universal Update)
# ---------------------------------------------------------------------------


async def _bg_external(job_id: str, *, session_mode: str = "eod_full") -> None:
    """Run external fetch steps in order.

    ``intraday_light``: company sync + macro only (Ticklore Refresh All during session).
    ``eod_full``: full pipeline with per-step freshness guards.
    """
    from collections.abc import Awaitable, Callable

    if session_mode == "intraday_light":
        _append(
            job_id,
            "Intraday light refresh — EOD prices and pkfinance deferred until after close.",
        )
        steps_intraday: list[tuple[str, Callable[[str], Awaitable[None]]]] = [
            ("Sync companies (PSX symbols)", _bg_sync_companies),
            (
                "Macro (SBP / CPI / PKR)",
                lambda step_id: _bg_macro(step_id, skip_if_fresh_today=True),
            ),
        ]
        try:
            for name, fn in steps_intraday:
                _append(job_id, f"Starting: {name}")
                step_id = _new_job(name)
                await fn(step_id)
                status = _jobs.get(step_id, {}).get("status")
                if status == "failed":
                    _append(job_id, f"FAILED at: {name}")
                    _finish(job_id, success=False)
                    return
                _append(job_id, f"Completed: {name}")
            _append(job_id, "Intraday light refresh complete.")
            _finish(job_id)
        except Exception as exc:
            _append(job_id, f"FATAL: {exc}")
            _finish(job_id, success=False)
            _log.error("pipeline.external.intraday_light.failed", error=str(exc))
        return

    from app.services.pipeline_freshness import is_external_refresh_complete_today

    try:
        async with async_session_factory() as db:
            if await is_external_refresh_complete_today(db):
                _append(
                    job_id,
                    "External refresh already completed today — nothing to do.",
                )
                _finish(job_id)
                return
    except Exception as exc:
        _log.warning("pipeline.external.freshness_check_failed", error=str(exc))

    async def _macro_step(step_id: str) -> None:
        await _bg_macro(step_id, skip_if_fresh_today=True)

    async def _prices_step(step_id: str) -> None:
        await _bg_prices(step_id, skip_if_fresh_today=True)

    async def _fundamentals_step(step_id: str) -> None:
        await _bg_fundamentals(step_id, force=False, skip_if_fresh_today=True)

    async def _bank_pdfs_step(step_id: str) -> None:
        await _bg_bank_pdfs(step_id)

    async def _rescore_step(step_id: str) -> None:
        await _bg_rescore(step_id, skip_if_fresh_today=True)

    steps: list[tuple[str, Callable[[str], Awaitable[None]]]] = [
        ("Sync companies (PSX symbols)", _bg_sync_companies),
        ("Macro (SBP / CPI / PKR)", _macro_step),
        ("Prices (PSX OHLCV)", _prices_step),
        ("Fundamentals (pkfinance)", _fundamentals_step),
        ("Bank PDF metrics", _bank_pdfs_step),
        ("Composite rescore", _rescore_step),
    ]
    try:
        for name, fn in steps:
            _append(job_id, f"Starting: {name}")
            step_id = _new_job(name)
            await fn(step_id)
            status = _jobs.get(step_id, {}).get("status")
            if status == "failed":
                _append(job_id, f"FAILED at: {name}")
                _finish(job_id, success=False)
                return
            _append(job_id, f"Completed: {name}")
        _append(job_id, "External refresh complete.")
        _finish(job_id)
    except Exception as exc:
        _append(job_id, f"FATAL: {exc}")
        _finish(job_id, success=False)
        _log.error("pipeline.external.failed", error=str(exc))


async def _bg_fundamentals_refresh(
    job_id: str,
    *,
    force: bool = True,
    rescore: bool = True,
) -> None:
    """Manual pkfinance scrape + optional rescore (Ticklore /refresh button)."""
    try:
        _append(job_id, "Starting pkfinance fundamentals scrape…")
        fund_step = _new_job("Fundamentals (pkfinance)")
        await _bg_fundamentals(fund_step, force=force, skip_if_fresh_today=False)
        if _jobs.get(fund_step, {}).get("status") == "failed":
            _append(job_id, "Fundamentals scrape failed.")
            _finish(job_id, success=False)
            return
        _append(job_id, "Fundamentals scrape finished.")

        if rescore:
            _append(job_id, "Running composite rescore…")
            rescore_step = _new_job("Composite rescore")
            await _bg_rescore(rescore_step, skip_if_fresh_today=False)
            if _jobs.get(rescore_step, {}).get("status") == "failed":
                _append(job_id, "Composite rescore failed.")
                _finish(job_id, success=False)
                return
            _append(job_id, "Composite rescore finished.")

        _append(job_id, "Pkfinance fundamentals refresh complete.")
        _finish(job_id)
    except Exception as exc:
        _append(job_id, f"FATAL: {exc}")
        _finish(job_id, success=False)
        _log.error("pipeline.fundamentals_refresh.failed", error=str(exc))


class ExternalTriggerBody(BaseModel):
    session_mode: str = "eod_full"


@router.post("/trigger/external")
async def trigger_external(body: ExternalTriggerBody | None = None) -> dict[str, str]:
    """Fire-and-forget external data refresh for Ticklore Refresh All.

    ``session_mode``: ``intraday_light`` (sync + macro) or ``eod_full`` (full pipeline).
  Returns immediately. Long-running scrapes continue in the background.
    """
    session_mode = body.session_mode if body is not None else "eod_full"
    job_id = _new_job("External Refresh")
    asyncio.create_task(_bg_external(job_id, session_mode=session_mode))
    _log.info("pipeline.trigger.external", job_id=job_id, session_mode=session_mode)
    return {"status": "triggered", "job_id": job_id}


# ---------------------------------------------------------------------------
# Trigger endpoints
# ---------------------------------------------------------------------------


@router.post("/trigger/macro", response_class=HTMLResponse)
async def trigger_macro() -> HTMLResponse:
    job_id = _new_job("Fetch Macro")
    asyncio.create_task(_bg_macro(job_id))
    _log.info("pipeline.trigger.macro", job_id=job_id)
    return HTMLResponse(_poll_div(job_id))


@router.post("/trigger/prices", response_class=HTMLResponse)
async def trigger_prices() -> HTMLResponse:
    job_id = _new_job("Backfill Prices")
    asyncio.create_task(_bg_prices(job_id))
    _log.info("pipeline.trigger.prices", job_id=job_id)
    return HTMLResponse(_poll_div(job_id))


@router.post("/trigger/fundamentals", response_class=HTMLResponse)
async def trigger_fundamentals() -> HTMLResponse:
    job_id = _new_job("Fetch Fundamentals")
    asyncio.create_task(_bg_fundamentals(job_id))
    _log.info("pipeline.trigger.fundamentals", job_id=job_id)
    return HTMLResponse(_poll_div(job_id))


class FundamentalsTriggerBody(BaseModel):
    force: bool = True
    rescore: bool = True


@router.post("/trigger/fundamentals/json")
async def trigger_fundamentals_json(
    body: FundamentalsTriggerBody | None = None,
) -> dict[str, str]:
    """JSON fire-and-forget pkfinance fundamentals + rescore for Ticklore /refresh."""
    payload = body or FundamentalsTriggerBody()
    job_id = _new_job("Pkfinance Fundamentals")
    asyncio.create_task(
        _bg_fundamentals_refresh(
            job_id, force=payload.force, rescore=payload.rescore
        )
    )
    _log.info("pipeline.trigger.fundamentals.json", job_id=job_id)
    return {"status": "triggered", "job_id": job_id}


@router.post("/trigger/bank-pdfs", response_class=HTMLResponse)
async def trigger_bank_pdfs() -> HTMLResponse:
    job_id = _new_job("Bank PDF Metrics")
    asyncio.create_task(_bg_bank_pdfs(job_id))
    _log.info("pipeline.trigger.bank_pdfs", job_id=job_id)
    return HTMLResponse(_poll_div(job_id))


@router.post("/trigger/rescore", response_class=HTMLResponse)
async def trigger_rescore() -> HTMLResponse:
    job_id = _new_job("Composite Rescore")
    asyncio.create_task(_bg_rescore(job_id))
    _log.info("pipeline.trigger.rescore", job_id=job_id)
    return HTMLResponse(_poll_div(job_id))


@router.post("/trigger/sync-companies", response_class=HTMLResponse)
async def trigger_sync_companies() -> HTMLResponse:
    job_id = _new_job("Sync Companies")
    asyncio.create_task(_bg_sync_companies(job_id))
    _log.info("pipeline.trigger.sync_companies", job_id=job_id)
    return HTMLResponse(_poll_div(job_id))
