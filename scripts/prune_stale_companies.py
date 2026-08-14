#!/usr/bin/env python
"""Deactivate stale/shell companies and purge their scores from discovery.

Runs the same hygiene pass as sync_psx_companies (denylist + illiquid filter).

Usage:
    python scripts/prune_stale_companies.py
    python scripts/prune_stale_companies.py --dry-run
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config import settings
from app.core.db import async_session_factory, engine
from app.core.logging import configure_logging
from app.services.company_hygiene_service import (
    deactivate_denylist,
    deactivate_illiquid_companies,
    purge_inactive_scores,
    prune_inactive_watchlist,
)


async def _run(dry_run: bool) -> None:
    async with async_session_factory() as db:
        if dry_run:
            denylist = await deactivate_denylist(db)
            illiquid = await deactivate_illiquid_companies(db)
            await db.rollback()
            print(
                f"[dry-run] Would deactivate {len(set(denylist) | set(illiquid))} companies:"
            )
            for sym in sorted(set(denylist) | set(illiquid)):
                tags = []
                if sym in denylist:
                    tags.append("denylist")
                if sym in illiquid:
                    tags.append("illiquid")
                print(f"  {sym:10s}  ({', '.join(tags)})")
            print("[dry-run] Would purge composite_scores + watchlist rows for inactive companies")
            await engine.dispose()
            return

        async with db.begin():
            denylist = await deactivate_denylist(db)
            illiquid = await deactivate_illiquid_companies(db)
            scores_purged = await purge_inactive_scores(db)
            watchlist_pruned = await prune_inactive_watchlist(db)

        deactivated = sorted(set(denylist) | set(illiquid))
        print(f"Deactivated {len(deactivated)} companies")
        if deactivated:
            print(", ".join(deactivated))
        print(f"Purged {scores_purged} composite score rows")
        print(f"Removed {watchlist_pruned} watchlist rows")

    await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Prune stale/shell PSX companies")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without writing to the database.",
    )
    args = parser.parse_args()
    configure_logging(log_level=settings.LOG_LEVEL, log_format=settings.LOG_FORMAT)
    asyncio.run(_run(dry_run=args.dry_run))


if __name__ == "__main__":
    main()
