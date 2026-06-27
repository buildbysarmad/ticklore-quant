# Phase 2 — DB Models & Migrations

Read these files before writing a single line:
- CLAUDE.md
- docs/non-negotiables.md
- docs/schema/schema.md
- docs/phases/phase-02-db-models.md

## Your Task

Implement all SQLAlchemy models and Alembic migrations for ticklore-quant.
Phase 1 must already be complete (uvicorn starts, health endpoint works).

**Implement exactly the schema in docs/schema/schema.md. No deviations.**
**All 9 tables. All FKs. All indexes. All check constraints.**
**Downgrade must work. Test it.**

## Acceptance Criteria

1. `alembic upgrade head` runs clean on a fresh PostgreSQL DB
2. `alembic downgrade base` runs clean with no orphaned tables
3. `psql -c "\dt"` shows all 9 tables after upgrade
4. All models import without errors: `python -c "from app.models import *"`
5. `mypy app/models/` passes
6. `pytest tests/integration/test_db.py` passes (upgrade + downgrade test)
7. `alembic revision --autogenerate` produces an empty migration (schema in sync)

When all 7 criteria pass, output:
```
PHASE 2 COMPLETE
Update CLAUDE.md line: Current: **Phase 2 — Complete**
Next: run /phase-3
```
