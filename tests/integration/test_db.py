"""Integration test: Alembic upgrade head + downgrade base round-trip."""

import asyncio

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings

EXPECTED_TABLES = {
    "sectors",
    "companies",
    "annual_fundamentals",
    "quarterly_fundamentals",
    "bank_metrics",
    "daily_prices",
    "macro_snapshots",
    "composite_scores",
    "pdf_extraction_jobs",
}


@pytest.mark.asyncio
async def test_migration_upgrade_downgrade_roundtrip() -> None:
    """Upgrade to head, verify all 9 tables exist, then downgrade to base and verify cleanup."""
    alembic_cfg = Config("alembic.ini")

    # Upgrade to head (run in thread to avoid nested event loop conflict)
    await asyncio.to_thread(command.upgrade, alembic_cfg, "head")

    engine = create_async_engine(settings.DATABASE_URL)
    async with engine.connect() as conn:
        table_names: set[str] = await conn.run_sync(
            lambda sync_conn: set(inspect(sync_conn).get_table_names())
        )
    await engine.dispose()

    assert EXPECTED_TABLES.issubset(table_names), (
        f"Missing tables after upgrade: {EXPECTED_TABLES - table_names}"
    )

    # Downgrade to base (run in thread to avoid nested event loop conflict)
    await asyncio.to_thread(command.downgrade, alembic_cfg, "base")

    engine = create_async_engine(settings.DATABASE_URL)
    async with engine.connect() as conn:
        table_names = await conn.run_sync(
            lambda sync_conn: set(inspect(sync_conn).get_table_names())
        )
    await engine.dispose()

    remaining = EXPECTED_TABLES.intersection(table_names)
    assert not remaining, f"Tables still present after downgrade: {remaining}"
