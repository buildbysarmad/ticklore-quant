# Non-Negotiables

These rules are absolute. They apply to every phase, every file, every function.
Do not deviate. Do not add "simplified for now" shortcuts. Do not leave TODOs.

## Code Quality

- **No placeholder logic.** Every function must be complete and working.
- **No TODO stubs.** If something is deferred to a later phase, it is explicitly
  out of scope — do not add a stub.
- **No "simplified for now".** Production-grade from the first line of Phase 1.
- **Typed everything.** All functions have full type hints. SQLAlchemy models use
  mapped_column() with explicit types. Pydantic schemas cover every field.
- **Structured logging everywhere.** Use structlog with context binding. Never
  use print() for diagnostic output.
- **Error handling is not optional.** Every external call (DB, HTTP, file I/O)
  is wrapped with specific exception handling and logged with context.

## Configuration

- All config via environment variables using pydantic-settings BaseSettings.
- No hardcoded strings, URLs, credentials, or magic numbers anywhere.
- `.env.example` is always kept in sync with the actual settings class.
- Secret values (DB DSN, pkfinance credentials) never appear in logs.

## Database

- Every schema change goes through Alembic. No raw `CREATE TABLE` in scripts.
- All migrations are reversible (downgrade() must be implemented).
- Foreign keys enforced at DB level, not just ORM level.
- Every table has `created_at` and `updated_at` timestamps.
- Use `TIMESTAMPTZ` (not `TIMESTAMP`) for all datetime columns.
- Indexes on all foreign keys and any column used in WHERE/ORDER BY.

## Scraping (pkfinance.info)

- This is a **personal paid subscription** accessed responsibly at low frequency.
- Rate limit: minimum 3-second delay between requests. Prefer 5 seconds.
- Aggressive local caching: cache every successful response to DB and/or disk.
  Never re-fetch something already cached unless explicitly forced.
- Session authentication: load cookies at startup, refresh on 401/403.
- On any non-200 response: log with full context, back off, do not retry in a loop.
- Never scrape during PSX trading hours (9:30 AM – 3:30 PM PKT) to avoid
  interfering with live sessions.

## Security

- No secrets in git. `.env` is in `.gitignore`. Only `.env.example` is committed.
- SQL parameters always via SQLAlchemy bound params. No string interpolation in queries.
- All user-facing inputs validated through Pydantic before reaching DB layer.
- HTMX endpoints return only what is needed; never serialize full ORM objects directly.

## Testing

- Every scraper function has a corresponding unit test with a mocked HTTP response.
- Every scoring function has a unit test with known input → expected score.
- Every Alembic migration is tested with upgrade + downgrade in CI.
- Test fixtures use pytest fixtures; no global state between tests.

## Architecture Boundaries

- `app/scrapers/` — only HTTP and parsing logic. No business logic.
- `app/analysis/` — only scoring and signal logic. No DB writes.
- `app/services/` — orchestrates scrapers + analysis + DB. The only layer that
  touches both.
- `app/api/` — FastAPI routes only. Delegates everything to services.
- `app/models/` — SQLAlchemy ORM models only. No business logic.
- `app/schemas/` — Pydantic schemas only. No ORM imports.

## Naming Conventions

- Files: `snake_case.py`
- Classes: `PascalCase`
- DB tables: `snake_case` plural (e.g. `annual_fundamentals`)
- Alembic revisions: prefix with phase number (e.g. `p1_initial_schema`)
- Constants: `UPPER_SNAKE_CASE` in `app/core/constants.py`
