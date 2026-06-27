# Phase 2 — DB Models & Migrations

## Goal
All SQLAlchemy ORM models complete. Alembic configured. Initial migration
creates all tables with correct types, constraints, and indexes.

## Deliverables

### `app/models/base.py`
- `Base = DeclarativeBase()`
- `TimestampMixin` with `created_at`, `updated_at` (TIMESTAMPTZ, server_default=now())
- `updated_at` auto-updates via SQLAlchemy `onupdate`

### All models in `app/models/`
One file per table. Each model:
- Inherits `Base` and `TimestampMixin`
- Uses `mapped_column()` with explicit Python types
- Defines `__tablename__`
- Has `__repr__` for debugging
- FK columns have explicit `ForeignKey` with `ondelete` strategy

Models to implement (see schema.md for full DDL):
- `sector.py` → Sector
- `company.py` → Company
- `annual_fundamental.py` → AnnualFundamental
- `quarterly_fundamental.py` → QuarterlyFundamental
- `bank_metric.py` → BankMetric
- `daily_price.py` → DailyPrice
- `macro_snapshot.py` → MacroSnapshot
- `composite_score.py` → CompositeScore
- `pdf_extraction_job.py` → PdfExtractionJob

### `app/models/__init__.py`
Imports all models so Alembic autogenerate can detect them.

### `alembic/env.py`
- Async-compatible (uses `run_sync` pattern)
- `target_metadata = Base.metadata`
- Reads `DATABASE_URL` from settings

### Initial migration: `p1_initial_schema`
- `upgrade()`: Creates all 9 tables with full DDL (columns, FKs, indexes, check constraints)
- `downgrade()`: Drops all tables in correct FK order

## Tests
- `tests/integration/test_db.py`:
  - Runs migration up and down against a test DB
  - Verifies all 9 tables exist after upgrade
  - Verifies all tables removed after downgrade

## Definition of Done
- `alembic upgrade head` completes without errors on a fresh DB
- `alembic downgrade base` completes without errors
- All models importable, mypy clean
