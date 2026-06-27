# Phase 5 — Macro Data

Read these files before writing a single line:
- CLAUDE.md
- docs/non-negotiables.md
- docs/data-sources.md

## Your Task

Build fetchers for SBP policy rate, PBS CPI, and PKR/USD rate.
Persist to `macro_snapshots` table with upsert-by-date.

## Deliverables

### `app/scrapers/macro.py`
Three async functions (no class needed, these are simple):

`async fetch_policy_rate() -> MacroRateResult`:
- Scrapes SBP monetary policy page for current policy rate + effective date
- Returns `MacroRateResult(rate: Decimal, effective_date: date, source_url: str)`

`async fetch_cpi() -> MacroCpiResult`:
- Scrapes PBS CPI release page
- Returns `MacroCpiResult(cpi_yoy: Decimal, cpi_mom: Decimal, reference_month: date)`

`async fetch_pkr_usd() -> MacroFxResult`:
- GET `https://api.frankfurter.app/latest?to=PKR`
- Returns `MacroFxResult(pkr_per_usd: Decimal, rate_date: date)`
- Handles API errors gracefully (return None, log warning)

### `app/services/ingest_service.py` (extend)
`async ingest_macro(db: AsyncSession)`:
- Calls all three fetchers concurrently via `asyncio.gather`
- Upserts to `macro_snapshots` keyed on today's date
- If any fetcher fails: log error, proceed with others (partial update is OK)

`async get_latest_macro(db: AsyncSession) -> MacroSnapshot | None`:
- Returns most recent macro_snapshot row
- Used by scoring engine for macro adjustment

## Acceptance Criteria

1. `fetch_pkr_usd()` with mocked frankfurter response → correct Decimal
2. `ingest_macro(db)` with all three mocked → single row in macro_snapshots
3. Partial failure (one fetcher raises) → other two still persisted
4. `get_latest_macro(db)` returns most recent row
5. All unit tests pass with mocked HTTP

When done, output:
```
PHASE 5 COMPLETE
Update CLAUDE.md line: Current: **Phase 5 — Complete**
Next: run /phase-6
```
