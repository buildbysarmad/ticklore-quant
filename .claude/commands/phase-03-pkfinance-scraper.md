# Phase 3 — pkfinance Scraper

## Goal
Authenticated, rate-limited, cached scraper for pkfinance.info.
Covers: session login, annual fundamentals, quarterly fundamentals, company list.

## Non-Negotiables (Phase-Specific)
- Never scrape during PSX hours (09:30–15:30 PKT). Raise `ScrapingBlockedError` if attempted.
- Minimum `SCRAPER_RATE_LIMIT_SECONDS` between requests (default 5).
- Cache every successful response to DB before returning. Never re-fetch fresh cache.
- Secrets (email, password) never appear in logs. Log `PKFINANCE_EMAIL[:3]***` max.

## Deliverables

### `app/scrapers/base.py`
`RateLimitedSession` base class:
- `httpx.AsyncClient` with cookie jar persistence
- `_rate_limit()` enforces min delay between requests using asyncio.sleep
- `_check_trading_hours()` raises `ScrapingBlockedError` during PSX hours
- `_log_request(url, status, cached)` structured log on every request
- Retry logic: max 2 retries on 429/503, exponential backoff, no retry on 401/403/404

### `app/scrapers/pkfinance.py`
`PkfinanceScraper(RateLimitedSession)`:
- `async login()` — POST credentials, persist session cookies to a local file
  (`~/.ticklore-quant/pkfinance_session.json`), reuse on next startup
- `async fetch_annual(symbol: str) -> dict` — GET `/kse/fundamentals/{symbol}`
- `async fetch_quarterly(symbol: str) -> dict` — GET `/kse/fundamentals_research/{symbol}`
- `async fetch_company_list() -> list[dict]` — GET company directory page
- Cache check pattern:
  ```python
  # Before any HTTP call:
  cached = await db.get_cached(symbol, data_type, max_age_days=90)
  if cached:
      return cached.raw_data
  # After fetch:
  await db.save_raw_cache(symbol, data_type, raw_html)
  ```

### `app/parsers/pkfinance_annual.py`
`parse_annual(html: str, symbol: str) -> AnnualFundamentalData`:
- BeautifulSoup4 parsing of pkfinance annual table
- Returns Pydantic model with all ~33 fields, nullable
- Handles: missing fields (None), comma-formatted numbers, % strings, negative values in parens
- Logs a warning for each field that fails to parse (does not raise)

### `app/parsers/pkfinance_quarterly.py`
Same pattern for quarterly data.

### `app/core/constants.py`
```python
PKFINANCE_ANNUAL_CACHE_DAYS = 90
PKFINANCE_QUARTERLY_CACHE_DAYS = 30
PSX_OPEN = "09:30"
PSX_CLOSE = "15:30"
PSX_TIMEZONE = "Asia/Karachi"
```

### `app/services/ingest_service.py` (initial)
`async ingest_company_fundamentals(symbol: str, db: AsyncSession)`:
- Calls scraper → parser → upsert to annual_fundamentals / quarterly_fundamentals
- Logs full context: symbol, fiscal_year, fields_parsed, fields_null

## Tests
- `tests/unit/scrapers/test_pkfinance.py`:
  - Mock httpx responses, assert correct parse output
  - Assert rate limit called between requests
  - Assert ScrapingBlockedError raised during PSX hours
- `tests/unit/parsers/test_pkfinance_annual.py`:
  - Parse fixture HTML, assert all fields extracted correctly
  - Assert graceful None on missing fields

## Definition of Done
- `ingest_company_fundamentals("ENGRO")` runs without network errors (mocked)
- Parsed data persists to DB via upsert
- All scraper + parser unit tests pass
