# Phase 12 — Scheduler & Nginx Integration

Read these files before writing a single line:
- CLAUDE.md
- docs/non-negotiables.md
- docs/data-sources.md (Data Freshness Matrix)
- docs/architecture.md (Nginx Integration section)

## Your Task

Wire APScheduler jobs for automated data refresh and scoring.
Produce the Nginx config block for Ticklore integration.
Run a full integration smoke test.

## Deliverables

### `scheduler/jobs.py`
APScheduler job definitions using `AsyncIOScheduler`.

**Job 1: Daily Price Ingest** — `ingest_daily_prices`
- Schedule: weekdays at 16:00 PKT (30 min after PSX close)
- Action: `ingest_prices(symbol, db)` for all active companies
- Concurrency: max 5 symbols in parallel (semaphore)
- Log: start, per-symbol result, total duration

**Job 2: PKR/USD Rate** — `refresh_pkr_usd`
- Schedule: every day at 09:00 PKT
- Action: `fetch_pkr_usd()` → upsert macro_snapshot

**Job 3: Macro Data Refresh** — `refresh_macro`
- Schedule: 1st of each month at 08:00 PKT
- Action: `ingest_macro(db)` (all three macro sources)

**Job 4: Fundamental Ingest** — `ingest_fundamentals`
- Schedule: Saturday 02:00 PKT (weekly, not daily — low frequency for pkfinance)
- Runs only outside PSX hours (always true at 02:00)
- Action: `ingest_company_fundamentals(symbol, db)` for all active companies
- Concurrency: sequential with 5s delay between companies

**Job 5: Full Rescore** — `run_scoring`
- Schedule: Saturday 06:00 PKT (after fundamental ingest completes)
- Action: `run_full_scoring(db)`
- Logs: signal distribution summary after completion

**Job 6: PDF Bank Extraction** — `extract_bank_pdfs`
- Schedule: Sunday 03:00 PKT (monthly during earnings season, weekly otherwise)
- Action: process all `pdf_extraction_job` rows with status `pending`

### `app/main.py` (extend)
- Start scheduler in lifespan startup
- Shutdown scheduler gracefully in lifespan shutdown
- Add `GET /analyzer/scheduler/jobs` endpoint showing next run times

### `nginx/ticklore-quant.conf`
```nginx
# ticklore-quant integration block
# Add inside your existing Nginx server {} block

location /analyzer/ {
    proxy_pass         http://127.0.0.1:28402/analyzer/;
    proxy_http_version 1.1;
    proxy_set_header   Host              $host;
    proxy_set_header   X-Real-IP         $remote_addr;
    proxy_set_header   X-Forwarded-For   $proxy_add_x_forwarded_for;
    proxy_set_header   X-Forwarded-Proto $scheme;
    proxy_read_timeout 30s;
    proxy_connect_timeout 5s;

    # HTMX streaming support
    proxy_buffering    off;
}
```

### `scripts/smoke_test.py`
Full integration smoke test (requires running app + populated DB):
```
Checks:
  [✓] Health endpoint responds 200
  [✓] Screener returns > 0 companies
  [✓] At least 1 BUY signal exists
  [✓] Company detail for first BUY company loads
  [✓] Macro banner returns HTML
  [✓] Scheduler shows 6 jobs registered
  [✓] /analyzer/ dashboard renders
```

## Acceptance Criteria

1. `AsyncIOScheduler` starts without error in app lifespan
2. `GET /analyzer/scheduler/jobs` lists 6 jobs with next_run_time
3. Job 1 (daily prices) fires at correct time (verify with `.next_run_time`)
4. Job 4 (fundamentals) respects `SCRAPER_RATE_LIMIT_SECONDS` between companies
5. Nginx config block: `nginx -t` passes with no errors
6. `python scripts/smoke_test.py` — all checks green
7. `curl http://localhost:28402/analyzer/health` → 200 (standalone)
8. With Nginx running: `curl http://localhost:28400/analyzer/health` → 200 (proxied)

## Final Milestone

When Phase 12 is complete:
- Update CLAUDE.md: `Current: **Phase 12 — COMPLETE (all phases done)**`
- Output full summary:
  ```
  ╔══════════════════════════════════╗
  ║  ticklore-quant — BUILD COMPLETE ║
  ╚══════════════════════════════════╝

  Phases completed: 12/12
  Port: 28402
  Integration: /analyzer/* via Nginx
  Standalone: uvicorn app.main:app --port 28402

  Smoke test: python scripts/smoke_test.py
  Force rescore: python scripts/force_rescore.py
  Backfill prices: python scripts/backfill_prices.py
  ```
