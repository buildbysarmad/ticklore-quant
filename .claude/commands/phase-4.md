# Phase 4 — PSX Price Data

Read these files before writing a single line:
- CLAUDE.md
- docs/non-negotiables.md
- docs/data-sources.md

## Your Task

Integrate `psxdata` Python library for EOD price ingestion. Build the delta-fetch
pattern (only fetch dates not already in DB). Build the backfill script for ~5 years
of history. Persist to `daily_prices` table.

## Deliverables

### `app/scrapers/psx_prices.py`
`PsxPriceFetcher`:
- Uses `psxdata` library (not custom HTTP) as the primary interface
- `async fetch_eod_history(symbol: str, start_date: date, end_date: date) -> list[OHLCVRow]`
- Delta fetch logic: query DB for latest date per symbol, only fetch from there
- Handles symbols with no existing data (full 5-year backfill)
- Rate limiting inherited from base: `asyncio.sleep(1)` between symbols minimum
- Handles `psxdata` exceptions: log + skip (do not crash ingest loop)

### `app/services/ingest_service.py` (extend)
`async ingest_prices(symbol: str, db: AsyncSession)`:
- Calls fetcher → upsert to `daily_prices` (ON CONFLICT DO NOTHING for existing dates)
- Logs: symbol, new_rows, skipped_rows, date_range

### `scripts/backfill_prices.py`
Standalone script (not FastAPI):
- Loads all active companies from DB
- For each: calls ingest_prices with 5-year window
- Progress output: `[47/98] ENGRO — 1247 rows inserted`
- Dry-run flag: `--dry-run` prints what would be fetched without writing

## Acceptance Criteria

1. `psxdata` imports without error
2. `PsxPriceFetcher.fetch_eod_history("ENGRO", ...)` with mocked psxdata → returns typed list
3. Delta fetch: if DB has data to 2024-01-15, fetcher only requests 2024-01-16 onward
4. `ingest_prices("ENGRO", db)` with mocked fetcher → rows in `daily_prices`
5. Duplicate dates → upsert no-ops (no unique constraint violation)
6. `python scripts/backfill_prices.py --dry-run` runs without DB writes
7. Unit tests for delta-fetch logic pass

When done, output:
```
PHASE 4 COMPLETE
Update CLAUDE.md line: Current: **Phase 4 — Complete**
Next: run /phase-5
```
