#!/usr/bin/env python
"""Seed sectors and KSE-100 companies into the database.

Idempotent: uses ON CONFLICT DO NOTHING so it is safe to re-run.
Banks are flagged with is_bank=True for the bank-specific scoring path.

Usage:
    python scripts/seed_companies.py
    python scripts/seed_companies.py --dry-run
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import structlog
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.config import settings
from app.core.db import async_session_factory, engine
from app.core.logging import configure_logging
from app.models.company import Company
from app.models.sector import Sector

# ---------------------------------------------------------------------------
# Sectors
# ---------------------------------------------------------------------------

SECTORS: list[dict[str, str]] = [
    {"name": "Commercial Banks", "slug": "commercial-banks"},
    {"name": "Oil & Gas Exploration", "slug": "oil-gas-exploration"},
    {"name": "Oil & Gas Marketing", "slug": "oil-gas-marketing"},
    {"name": "Fertilizer", "slug": "fertilizer"},
    {"name": "Cement", "slug": "cement"},
    {"name": "Power Generation & Distribution", "slug": "power-generation"},
    {"name": "Textile Composite", "slug": "textile-composite"},
    {"name": "Technology & Communication", "slug": "technology-communication"},
    {"name": "Pharmaceutical", "slug": "pharmaceutical"},
    {"name": "Food & Personal Care", "slug": "food-personal-care"},
    {"name": "Chemical", "slug": "chemical"},
    {"name": "Automobile Assembler", "slug": "automobile-assembler"},
    {"name": "Engineering", "slug": "engineering"},
    {"name": "Insurance", "slug": "insurance"},
    {"name": "Investment Banks / Investment Companies / Securities", "slug": "investment-banks"},
    {"name": "Refinery", "slug": "refinery"},
    {"name": "Tobacco", "slug": "tobacco"},
    {"name": "Cable & Electric Goods", "slug": "cable-electric"},
    {"name": "Vanaspati & Allied Industries", "slug": "vanaspati"},
    {"name": "Paper & Board", "slug": "paper-board"},
]

# ---------------------------------------------------------------------------
# Companies  (symbol, name, sector_slug, is_bank)
# ---------------------------------------------------------------------------

COMPANIES: list[tuple[str, str, str, bool]] = [
    # --- Commercial Banks ---
    ("HBL",   "Habib Bank Limited",                       "commercial-banks", True),
    ("UBL",   "United Bank Limited",                      "commercial-banks", True),
    ("MCB",   "MCB Bank Limited",                         "commercial-banks", True),
    ("ABL",   "Allied Bank Limited",                      "commercial-banks", True),
    ("BAHL",  "Bank Al-Habib Limited",                    "commercial-banks", True),
    ("BAFL",  "Bank Alfalah Limited",                     "commercial-banks", True),
    ("BOP",   "The Bank of Punjab",                       "commercial-banks", True),
    ("NBP",   "National Bank of Pakistan",                "commercial-banks", True),
    ("MEBL",  "Meezan Bank Limited",                      "commercial-banks", True),
    ("AKBL",  "Askari Bank Limited",                      "commercial-banks", True),
    ("JSBL",  "JS Bank Limited",                          "commercial-banks", True),
    ("SNBL",  "Soneri Bank Limited",                      "commercial-banks", True),
    ("SCBPL", "Standard Chartered Bank (Pakistan) Limited","commercial-banks", True),
    ("SILK",  "Silkbank Limited",                         "commercial-banks", True),
    ("SMBL",  "Summit Bank Limited",                      "commercial-banks", True),

    # --- Oil & Gas Exploration ---
    ("OGDC",  "Oil & Gas Development Company Limited",    "oil-gas-exploration", False),
    ("PPL",   "Pakistan Petroleum Limited",               "oil-gas-exploration", False),
    ("MARI",  "Mari Petroleum Company Limited",           "oil-gas-exploration", False),
    ("POL",   "Pakistan Oilfields Limited",               "oil-gas-exploration", False),

    # --- Oil & Gas Marketing ---
    ("PSO",   "Pakistan State Oil Company Limited",       "oil-gas-marketing", False),
    ("APL",   "Attock Petroleum Limited",                 "oil-gas-marketing", False),
    ("HASCOL","Hascol Petroleum Limited",                 "oil-gas-marketing", False),
    ("SHEL",  "Shell Pakistan Limited",                   "oil-gas-marketing", False),
    ("SNGP",  "Sui Northern Gas Pipelines Limited",       "oil-gas-marketing", False),
    ("SSGC",  "Sui Southern Gas Company Limited",         "oil-gas-marketing", False),

    # --- Refinery ---
    ("ATRL",  "Attock Refinery Limited",                  "refinery", False),
    ("BYCO",  "Byco Petroleum Pakistan Limited",          "refinery", False),
    ("PARCO", "Pak-Arab Refinery Company Limited",        "refinery", False),
    ("NRL",   "National Refinery Limited",                "refinery", False),

    # --- Fertilizer ---
    ("ENGRO", "Engro Corporation Limited",                "fertilizer", False),
    ("EFERT", "Engro Fertilizers Limited",                "fertilizer", False),
    ("FFC",   "Fauji Fertilizer Company Limited",         "fertilizer", False),
    ("FFBL",  "Fauji Fertilizer Bin Qasim Limited",       "fertilizer", False),
    ("FATIMA","Fatima Fertilizer Company Limited",         "fertilizer", False),

    # --- Cement ---
    ("LUCK",  "Lucky Cement Limited",                     "cement", False),
    ("MLCF",  "Maple Leaf Cement Factory Limited",        "cement", False),
    ("DGKC",  "D.G. Khan Cement Company Limited",         "cement", False),
    ("FCCL",  "Fauji Cement Company Limited",             "cement", False),
    ("CHCC",  "Cherat Cement Company Limited",            "cement", False),
    ("KOHC",  "Kohat Cement Company Limited",             "cement", False),
    ("PIOC",  "Pioneer Cement Limited",                   "cement", False),
    ("ACPL",  "Attock Cement (Pakistan) Limited",         "cement", False),
    ("BWCL",  "Bestway Cement Limited",                   "cement", False),

    # --- Power Generation & Distribution ---
    ("HUBC",  "The Hub Power Company Limited",            "power-generation", False),
    ("KAPCO", "Kot Addu Power Company Limited",           "power-generation", False),
    ("KEL",   "K-Electric Limited",                       "power-generation", False),
    ("NCPL",  "Nishat Chunian Power Limited",             "power-generation", False),
    ("PKGP",  "PakGen Power Limited",                     "power-generation", False),
    ("EPQL",  "Engro Powergen Qadirpur Limited",          "power-generation", False),
    ("LOTCHEM","Lotte Chemical Pakistan Limited",          "chemical", False),

    # --- Textile Composite ---
    ("NML",   "Nishat Mills Limited",                     "textile-composite", False),
    ("KTML",  "Kohinoor Textile Mills Limited",           "textile-composite", False),
    ("GATM",  "Gul Ahmed Textile Mills Limited",          "textile-composite", False),
    ("GITH",  "Gul Ahmed International Limited",          "textile-composite", False),
    ("CLCL",  "Colony Limited",                           "textile-composite", False),

    # --- Technology & Communication ---
    ("TRG",   "TRG Pakistan Limited",                     "technology-communication", False),
    ("SYS",   "Systems Limited",                          "technology-communication", False),
    ("PTC",   "Pakistan Telecommunication Company Limited","technology-communication", False),
    ("NETSOL","NetSol Technologies Limited",              "technology-communication", False),

    # --- Pharmaceutical ---
    ("SEARL", "The Searle Company Limited",               "pharmaceutical", False),
    ("ABOT",  "Abbott Laboratories (Pakistan) Limited",   "pharmaceutical", False),
    ("HINOON","Highnoon Laboratories Limited",            "pharmaceutical", False),
    ("FEROZ", "Ferozsons Laboratories Limited",           "pharmaceutical", False),
    ("GLAXO", "GlaxoSmithKline Pakistan Limited",         "pharmaceutical", False),
    ("SIEM",  "Sanofi-Aventis Pakistan Limited",          "pharmaceutical", False),
    ("IBLHL", "IBL HealthCare Limited",                   "pharmaceutical", False),

    # --- Food & Personal Care ---
    ("NESTLE","Nestle Pakistan Limited",                  "food-personal-care", False),
    ("ULEVER","Unilever Pakistan Limited",                "food-personal-care", False),
    ("UNITY", "Unity Foods Limited",                      "food-personal-care", False),
    ("QUICE", "Quice Food Industries Limited",            "food-personal-care", False),
    ("FFL",   "Fauji Foods Limited",                      "food-personal-care", False),

    # --- Automobile Assembler ---
    ("INDU",  "Indus Motor Company Limited",              "automobile-assembler", False),
    ("PSMC",  "Pak Suzuki Motor Company Limited",         "automobile-assembler", False),
    ("HCAR",  "Honda Atlas Cars (Pakistan) Limited",      "automobile-assembler", False),
    ("ATLH",  "Atlas Honda Limited",                      "automobile-assembler", False),
    ("GHNI",  "Ghandhara Nissan Limited",                 "automobile-assembler", False),

    # --- Engineering ---
    ("ASTL",  "Amreli Steels Limited",                    "engineering", False),
    ("ISL",   "International Steels Limited",             "engineering", False),
    ("MUGHAL","Mughal Iron & Steel Industries Limited",   "engineering", False),
    ("DSFL",  "Dewan Salman Fibre Limited",               "engineering", False),

    # --- Chemical ---
    ("SITC",  "Sitara Chemical Industries Limited",       "chemical", False),
    ("ICI",   "ICI Pakistan Limited",                     "chemical", False),
    ("NRSL",  "Nimir Resins Limited",                     "chemical", False),

    # --- Investment Banks ---
    ("JSCL",  "JS Investments Limited",                   "investment-banks", False),
    ("PAKD",  "Pak Datacom Limited",                      "investment-banks", False),

    # --- Insurance ---
    ("JLICL", "Jubilee Life Insurance Company Limited",   "insurance", False),
    ("EFUG",  "EFU General Insurance Limited",            "insurance", False),
    ("PAKRI", "Pakistan Reinsurance Company Limited",     "insurance", False),

    # --- Tobacco ---
    ("PAKT",  "Pakistan Tobacco Company Limited",         "tobacco", False),

    # --- Cable & Electric ---
    ("PAEL",  "Pakistan Elektron Limited",                "cable-electric", False),

    # --- Paper & Board ---
    ("CEPB",  "Century Paper & Board Mills Limited",      "paper-board", False),
    ("PAKP",  "Packages Limited",                         "paper-board", False),
]


async def _run(dry_run: bool, *, dispose_engine: bool = True) -> None:
    log = structlog.get_logger(__name__)

    async with async_session_factory() as db:
        async with db.begin():
            # --- 1. Upsert sectors ---
            for sector_data in SECTORS:
                stmt = pg_insert(Sector).values(**sector_data)
                stmt = stmt.on_conflict_do_nothing(index_elements=["slug"])
                await db.execute(stmt)

            if dry_run:
                print(f"[dry-run] Would upsert {len(SECTORS)} sectors.")
            else:
                log.info("seed.sectors.done", count=len(SECTORS))

            # --- 2. Build slug → id map ---
            result = await db.execute(select(Sector))
            sector_map: dict[str, int] = {
                s.slug: s.id for s in result.scalars().all()
            }

            # --- 3. Upsert companies ---
            inserted = 0
            for symbol, name, sector_slug, is_bank in COMPANIES:
                sector_id = sector_map.get(sector_slug)
                if sector_id is None:
                    log.warning("seed.sector_not_found", slug=sector_slug, symbol=symbol)

                if dry_run:
                    print(
                        f"[dry-run] {symbol:10s}  {name[:45]:45s}  "
                        f"sector={sector_slug}  bank={is_bank}"
                    )
                    continue

                stmt = pg_insert(Company).values(
                    symbol=symbol,
                    name=name,
                    sector_id=sector_id,
                    is_bank=is_bank,
                    is_active=True,
                )
                stmt = stmt.on_conflict_do_nothing(index_elements=["symbol"])
                await db.execute(stmt)
                inserted += 1

            if not dry_run:
                log.info("seed.companies.done", attempted=len(COMPANIES))
                print(f"Seeded {len(SECTORS)} sectors and {inserted} companies (skipping existing).")

    if dispose_engine:
        await engine.dispose()


async def seed_companies_if_empty() -> bool:
    """Seed KSE-100 sectors/companies when the table is empty. Returns True if seed ran."""
    async with async_session_factory() as db:
        result = await db.execute(select(func.count()).select_from(Company))
        if int(result.scalar_one() or 0) > 0:
            return False
    await _run(dry_run=False, dispose_engine=False)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Seed KSE-100 sectors and companies into the database."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be inserted without writing any data.",
    )
    args = parser.parse_args()

    configure_logging(
        log_level=settings.LOG_LEVEL,
        log_format=settings.LOG_FORMAT,
    )

    asyncio.run(_run(dry_run=args.dry_run))


if __name__ == "__main__":
    main()
