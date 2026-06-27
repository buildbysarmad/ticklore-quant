# Phase 1 — Project Scaffold

Read these files before writing a single line:
- CLAUDE.md
- docs/non-negotiables.md
- docs/architecture.md
- docs/phases/phase-01-scaffold.md

## Your Task

Build the complete project scaffold for ticklore-quant. This is Phase 1 of 12.

**Do not build anything outside this phase scope.**
**Do not add placeholder code for future phases.**
**Every file must be complete and production-ready.**

## Acceptance Criteria

When you are done, the following must all be true:

1. `uvicorn app.main:app --port 28402` starts with zero errors
2. `GET /analyzer/health` returns `{"status": "ok", "db": "connected", "version": "0.1.0"}`
3. `pytest tests/integration/test_health.py` passes
4. `mypy app/` passes with zero errors
5. `ruff check app/` passes with zero warnings
6. structlog outputs JSON-formatted logs
7. `.env.example` has every setting documented with a comment
8. `requirements.txt` is fully pinned with `pip freeze > requirements.txt` equivalent

- [ ] `make start` brings up the PostgreSQL container, waits for healthy
      status, runs `alembic upgrade head` successfully, and starts uvicorn
      on port 28402
- [ ] `make stop` stops the container without destroying the data volume
- [ ] `make reset-db` wipes the volume, re-runs migrations cleanly
- [ ] `make db-shell` drops into psql and all tables from the initial
      migration are present
- [ ] DATABASE_URL in .env uses port 5434 and async driver
      (postgresql+asyncpg)
- [ ] docker-compose.yml, Makefile, scripts/start.sh, scripts/stop.sh all
      exist and scripts are chmod +x

When all 8 criteria pass, output:
```
PHASE 1 COMPLETE
Update CLAUDE.md line: Current: **Phase 1 — Complete**
Next: run /phase-2
```
