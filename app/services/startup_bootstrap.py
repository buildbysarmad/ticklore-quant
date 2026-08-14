"""Boot-time quant data fill — insert-only / skip-if-fresh; no deletes or hygiene purges."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

import structlog
from sqlalchemy import func, select

from app.core.config import settings
from app.core.db import async_session_factory
from app.models.index_price import IndexPrice
from app.services.pipeline_freshness import is_macro_fresh_today, is_prices_fresh_today

_log = structlog.get_logger(__name__)
_ROOT = Path(__file__).resolve().parent.parent.parent


def _load_seed_module():
    path = _ROOT / "scripts" / "seed_companies.py"
    spec = importlib.util.spec_from_file_location("ticklore_seed_companies", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"seed_companies.py not found at {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def _ensure_kse100_index() -> None:
    async with async_session_factory() as db:
        count = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(IndexPrice)
                    .where(IndexPrice.index_symbol == "KSE100")
                )
            ).scalar_one()
            or 0
        )
    if count > 0:
        return

    _log.info("startup.bootstrap.kse100_backfill")
    from app.scrapers.psx_index import PsxIndexFetcher
    from app.services.index_price_service import backfill_index_prices

    fetcher = PsxIndexFetcher()
    rows = await fetcher.fetch_eod_history("KSE100")
    if not rows:
        _log.warning("startup.bootstrap.kse100_empty")
        return

    async with async_session_factory() as db:
        await backfill_index_prices(db, "KSE100", rows=rows)
        await db.commit()
    _log.info("startup.bootstrap.kse100_done", rows=len(rows))


async def _refresh_macro_and_prices_if_stale() -> None:
    """Delta ingest only when today's macro/prices are missing — no company sync or purges."""
    from app.api.pipeline import _bg_macro, _bg_prices, _new_job

    async with async_session_factory() as db:
        macro_fresh = await is_macro_fresh_today(db)
        prices_fresh = await is_prices_fresh_today(db)

    if not macro_fresh:
        job_id = _new_job("Startup macro")
        await _bg_macro(job_id, skip_if_fresh_today=True)
        _log.info("startup.bootstrap.macro_done", job_id=job_id)
    else:
        _log.info("startup.bootstrap.macro_skipped", reason="fresh")

    if not prices_fresh:
        job_id = _new_job("Startup prices")
        await _bg_prices(job_id, skip_if_fresh_today=True)
        _log.info("startup.bootstrap.prices_done", job_id=job_id)
    else:
        _log.info("startup.bootstrap.prices_skipped", reason="fresh")


async def run_startup_bootstrap() -> None:
    if not settings.STARTUP_BOOTSTRAP_ENABLED:
        _log.info("startup.bootstrap.disabled")
        return

    _log.info("startup.bootstrap.start")
    await asyncio.sleep(1)

    try:
        seed_mod = _load_seed_module()
        if await seed_mod.seed_companies_if_empty():
            _log.info("startup.bootstrap.seed_companies_done")
    except Exception as exc:
        _log.warning("startup.bootstrap.seed_failed", error=str(exc))

    try:
        await _ensure_kse100_index()
    except Exception as exc:
        _log.warning("startup.bootstrap.kse100_failed", error=str(exc))

    try:
        await _refresh_macro_and_prices_if_stale()
    except Exception as exc:
        _log.error("startup.bootstrap.ingest_failed", error=str(exc))

    _log.info("startup.bootstrap.complete")
