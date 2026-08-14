#!/usr/bin/env python
"""Sync all PSX-listed companies (equities + ETFs) into the database.

Idempotent: safe to re-run. Updates name and sector on existing companies,
deactivates delisted ones. Never overwrites is_bank (preserve manual curation).

Usage:
    python scripts/sync_psx_companies.py
    python scripts/sync_psx_companies.py --dry-run
"""
from __future__ import annotations

import argparse
import asyncio
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx
import structlog
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.config import settings
from app.core.constants import SHELL_SYMBOL_DENYLIST
from app.core.db import async_session_factory, engine
from app.core.logging import configure_logging
from app.models.company import Company, LISTING_STATUS_DELISTED, LISTING_STATUS_NORMAL
from app.models.sector import Sector
from app.services.company_hygiene_service import run_company_hygiene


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

_PSX_SYMBOLS_URL = "https://dps.psx.com.pk/symbols"
_PSX_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; Ticklore/1.0)",
    "Accept": "application/json",
}


def _slugify(name: str) -> str:
    """'Oil & Gas Exploration' → 'oil-and-gas-exploration'"""
    s = name.lower().replace("&", "and")
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")


async def _run(dry_run: bool) -> None:
    log = structlog.get_logger(__name__)

    print("Fetching PSX symbols...")
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(_PSX_SYMBOLS_URL, headers=_PSX_HEADERS)
        resp.raise_for_status()
        raw: list[dict] = resp.json()

    # Filter: keep equities + ETFs, drop debt
    symbols = [s for s in raw if not s.get("isDebt", False)]
    etfs = sum(1 for s in symbols if s.get("isETF", False))
    print(
        f"Fetched {len(symbols)} symbols "
        f"({len(symbols) - etfs} equities, {etfs} ETFs — "
        f"{len(raw) - len(symbols)} debt filtered)"
    )

    if len(symbols) < 10:
        print("ERROR: Too few symbols returned — aborting")
        sys.exit(1)

    sector_names: set[str] = {
        s["sectorName"] for s in symbols if s.get("sectorName")
    }

    if dry_run:
        print(f"\n[dry-run] Would upsert {len(sector_names)} sectors:")
        for name in sorted(sector_names):
            print(f"  {_slugify(name):45s}  {name}")
        print(
            f"\n[dry-run] Would sync {len(symbols)} companies "
            f"(first 15 shown):"
        )
        for s in symbols[:15]:
            etf_flag = " [ETF]" if s.get("isETF") else ""
            print(
                f"  {s['symbol']:10s}  {(s.get('name') or '')[:40]:40s}  "
                f"{s.get('sectorName', '')}{etf_flag}"
            )
        if len(symbols) > 15:
            print(f"  ... and {len(symbols) - 15} more")
        await engine.dispose()
        return

    print(f"Upserting {len(sector_names)} sectors...")
    from datetime import date as _date
    today = _date.today()

    async with async_session_factory() as db:
        async with db.begin():
            for sector_name in sector_names:
                stmt = pg_insert(Sector).values(
                    name=sector_name,
                    slug=_slugify(sector_name),
                ).on_conflict_do_nothing(index_elements=["slug"])
                await db.execute(stmt)

            result = await db.execute(select(Sector))
            sector_map: dict[str, int] = {
                s.slug: s.id for s in result.scalars().all()
            }

            existing_result = await db.execute(select(Company.symbol))
            existing_symbols: set[str] = {row[0] for row in existing_result.all()}

            active_before_result = await db.execute(
                select(Company.symbol).where(Company.is_active.is_(True))
            )
            active_before: set[str] = {row[0] for row in active_before_result.all()}

            active_symbols: set[str] = set()
            new_count = 0
            updated_count = 0

            print(f"Syncing {len(symbols)} companies...")
            for sym_data in symbols:
                symbol = sym_data["symbol"].strip().upper()
                name = sym_data.get("name") or ""
                sector_name = sym_data.get("sectorName")
                sector_id = (
                    sector_map.get(_slugify(sector_name))
                    if sector_name
                    else None
                )
                active_symbols.add(symbol)

                stmt = pg_insert(Company).values(
                    **_company_upsert_values(symbol, name, sector_id, today)
                ).on_conflict_do_update(
                    index_elements=["symbol"],
                    set_=_company_upsert_update(symbol, name, sector_id, today),
                )
                await db.execute(stmt)

                if symbol in existing_symbols:
                    updated_count += 1
                else:
                    new_count += 1

            print(f"  New: {new_count}  Updated: {updated_count}")

            delisted = active_before - active_symbols
            if delisted:
                await db.execute(
                    update(Company)
                    .where(Company.symbol.in_(list(delisted)))
                    .values(is_active=False, listing_status=LISTING_STATUS_DELISTED, listing_status_as_of=today)
                )
                print(
                    f"Deactivated {len(delisted)} delisted: "
                    f"{', '.join(sorted(delisted))}"
                )
            else:
                print("No delistings detected.")

    print("Running company hygiene (denylist + illiquid)...")
    async with async_session_factory() as db:
        async with db.begin():
            hygiene = await run_company_hygiene(db)
    deactivated = hygiene.get("deactivated_symbols", [])
    if deactivated:
        print(
            f"Hygiene deactivated {len(deactivated)}: "
            f"{', '.join(deactivated)}"
        )
    print(
        f"Purged {hygiene.get('scores_purged', 0)} stale scores, "
        f"removed {hygiene.get('watchlist_pruned', 0)} watchlist rows"
    )

    print(f"Done. {len(active_symbols)} active companies in database.")
    log.info(
        "sync_psx_companies.done",
        active=len(active_symbols),
        new=new_count,
        updated=updated_count,
    )
    await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Sync all PSX-listed companies (equities + ETFs) "
            "into the database."
        )
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be synced without writing any data.",
    )
    args = parser.parse_args()

    configure_logging(
        log_level=settings.LOG_LEVEL, log_format=settings.LOG_FORMAT
    )
    asyncio.run(_run(dry_run=args.dry_run))


if __name__ == "__main__":
    main()
