# Phase 3 — pkfinance Scraper

Read these files before writing a single line:
- CLAUDE.md
- docs/non-negotiables.md
- docs/data-sources.md
- docs/phases/phase-03-pkfinance-scraper.md

## Your Task

Build the pkfinance.info authenticated scraper, parsers, and initial ingest service.
This is the most security-sensitive phase. The scraper accesses a personal paid subscription.

## Hard Rules (Repeat of Non-Negotiables)

- Rate limit: minimum `SCRAPER_RATE_LIMIT_SECONDS` (default 5) between any two HTTP calls
- Never scrape during 09:30–15:30 PKT. Raise `ScrapingBlockedError`.
- Cache before fetching. Never hit the network if fresh cache exists.
- PKFINANCE_PASSWORD must never appear in any log output.
- Session cookies persisted to `~/.ticklore-quant/pkfinance_session.json`

## Acceptance Criteria

1. `PkfinanceScraper` initializes without network calls
2. `scraper.login()` with mocked HTTP → cookies persisted to disk
3. `scraper.fetch_annual("ENGRO")` with mocked response → returns parsed dict
4. `scraper.fetch_annual("ENGRO")` called twice → second call hits cache, zero HTTP calls
5. Calling any fetch during mocked PSX hours → raises `ScrapingBlockedError`
6. `parse_annual(fixture_html, "ENGRO")` → all 33 fields populated with correct types
7. Missing fields in HTML → corresponding field is `None`, no exception raised
8. `pytest tests/unit/scrapers/` passes (100% coverage on scraper logic)
9. `pytest tests/unit/parsers/` passes
10. `ingest_company_fundamentals("ENGRO", db)` with mocked scraper → data in DB

When all 10 criteria pass, output:
```
PHASE 3 COMPLETE
Update CLAUDE.md line: Current: **Phase 3 — Complete**
Next: run /phase-4
```
