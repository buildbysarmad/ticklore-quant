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
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import async_session_factory, get_session
from app.core.templates import templates
from app.models.annual_fundamental import AnnualFundamental
from app.models.company import Company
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
        f'<p style="color:var(--yellow);font-size:12px;margin:4px 0;">&#9679; Starting…</p>'
        f"</div>"
    )


# ---------------------------------------------------------------------------
# Status endpoint
# ---------------------------------------------------------------------------


@router.get("/status")
async def pipeline_status(db: AsyncSession = Depends(get_session)) -> dict:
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

    return {
        "companies": await count(Company),
        "daily_prices": await count(DailyPrice),
        "annual_fundamentals": await count(AnnualFundamental),
        "macro_snapshots": await count(MacroSnapshot),
        "composite_scores": await count(CompositeScore),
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
            f'<div id="job-{job_id}" style="color:var(--red);font-size:12px;">Job not found.</div>'
        )
    return templates.TemplateResponse(
        request=request,
        name="partials/job_log.html",
        context={"job": job, "job_id": job_id, "elapsed": _elapsed(job)},
    )


# ---------------------------------------------------------------------------
# Background job implementations
# ---------------------------------------------------------------------------


async def _bg_macro(job_id: str) -> None:
    try:
        from app.services.ingest import ingest_macro
        from app.scrapers.macro import fetch_policy_rate, fetch_cpi, fetch_pkr_usd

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


async def _bg_prices(job_id: str) -> None:
    try:
        from app.scrapers.psx_prices import PsxPriceFetcher
        from app.services.ingest import ingest_prices

        _append(job_id, "Loading active companies…")
        async with async_session_factory() as db:
            result = await db.execute(
                select(Company).where(Company.is_active.is_(True)).order_by(Company.symbol)
            )
            companies = result.scalars().all()

        total = len(companies)
        _append(job_id, f"Found {total} companies. Starting price fetch…")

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


async def _bg_fundamentals(job_id: str) -> None:
    try:
        from app.core.config import settings
        from app.scrapers.pkfinance import PkfinanceScraper
        from app.services.ingest import ingest_company_fundamentals

        _append(job_id, "Authenticating with pkfinance.info…")
        scraper = PkfinanceScraper()
        await scraper.login()
        _append(job_id, "Login successful.")

        _append(job_id, "Loading active companies…")
        async with async_session_factory() as db:
            result = await db.execute(
                select(Company).where(Company.is_active.is_(True)).order_by(Company.symbol)
            )
            companies = result.scalars().all()

        total = len(companies)
        _append(
            job_id,
            f"Found {total} companies. Rate limit: {settings.SCRAPER_RATE_LIMIT_SECONDS}s between requests.",
        )

        for i, company in enumerate(companies, 1):
            try:
                async with async_session_factory() as db:
                    async with db.begin():
                        upserted = await ingest_company_fundamentals(
                            company.symbol, db, scraper=scraper
                        )
                if upserted:
                    _append(job_id, f"[{i}/{total}] {company.symbol} — {upserted} year(s) upserted")
                else:
                    _append(
                        job_id,
                        f"[{i}/{total}] {company.symbol} — 0 records (parse failed or no data returned)",
                    )
            except Exception as exc:
                _append(job_id, f"[{i}/{total}] {company.symbol} — ERROR: {exc}")

            if i < total:
                await asyncio.sleep(settings.SCRAPER_RATE_LIMIT_SECONDS)

        _append(job_id, f"Done. Processed {total} companies.")
        _finish(job_id)
    except Exception as exc:
        _append(job_id, f"FATAL: {exc}")
        _finish(job_id, success=False)
        _log.error("pipeline.fundamentals.failed", error=str(exc))


async def _bg_rescore(job_id: str) -> None:
    try:
        from app.services.score_service import run_full_scoring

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
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(_PSX_SYMBOLS_URL, headers=_PSX_HEADERS)
            resp.raise_for_status()
            raw: list[dict] = resp.json()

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

                    stmt = (
                        pg_insert(Company)
                        .values(
                            symbol=symbol,
                            name=name,
                            sector_id=sector_id,
                            is_bank=False,
                            is_active=True,
                        )
                        .on_conflict_do_update(
                            index_elements=["symbol"],
                            set_={"name": name, "sector_id": sector_id, "is_active": True},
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
                    await db.execute(
                        update(Company)
                        .where(Company.symbol.in_(list(delisted)))
                        .values(is_active=False)
                    )
                    _append(
                        job_id,
                        f"Deactivated {len(delisted)} delisted: {', '.join(sorted(delisted))}",
                    )
                else:
                    _append(job_id, "No delistings detected.")

        _append(job_id, f"Done. {len(active_symbols)} active companies in database.")
        _finish(job_id)

    except Exception as exc:
        _append(job_id, f"FATAL: {exc}")
        _finish(job_id, success=False)
        _log.error("pipeline.sync_companies.failed", error=str(exc))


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
