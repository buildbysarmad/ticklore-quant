# Phase 10 — FastAPI Routes

Read these files before writing a single line:
- CLAUDE.md
- docs/non-negotiables.md
- docs/architecture.md (Request Flow section)

## Your Task

Implement all FastAPI routes. All routes under `/analyzer` prefix.
Pydantic response schemas for every endpoint. No ORM objects returned directly.

## Deliverables

### `app/api/router.py`
Main router, prefix `/analyzer`, includes all sub-routers.

### `app/api/health.py`
```
GET /analyzer/health
→ {"status": "ok", "db": "connected", "version": "0.1.0", "scored_companies": int}
```

### `app/api/companies.py`
```
GET /analyzer/companies
    ?sector=string &is_bank=bool &search=string &limit=int &offset=int
→ PaginatedResponse[CompanyListItem]

GET /analyzer/companies/{symbol}
→ CompanyDetail (includes latest composite_score, latest annual_fundamental)

GET /analyzer/companies/{symbol}/scores
    ?limit=int
→ list[CompositeScoreResponse] (historical scores)

GET /analyzer/companies/{symbol}/prices
    ?days=int (default 365)
→ PriceHistoryResponse (for Plotly chart data)

GET /analyzer/companies/{symbol}/fundamentals
→ FundamentalsResponse (annual + quarterly history)
```

### `app/api/screener.py`
```
GET /analyzer/screener
    ?signal=BUY|HOLD|SELL
    &sector=string
    &is_bank=bool
    &min_score=float
    &sort_by=composite_score|universe_rank|symbol
    &limit=int (default 50, max 100)
    &offset=int
→ PaginatedResponse[ScreenerRow]
```
`ScreenerRow` includes: symbol, name, sector, signal, signal_strength,
composite_score, universe_rank, sector_rank, latest_close, scored_at

### `app/api/scores.py`
```
GET /analyzer/scores/latest
→ ScoringRunSummary (count by signal, last scored_at, macro snapshot used)

POST /analyzer/scores/trigger
→ {"status": "triggered", "job_id": str}
  (triggers background rescore via asyncio.create_task, returns immediately)
```

### `app/schemas/` — All response schemas
Every endpoint has a corresponding Pydantic response model.
`model_config = ConfigDict(from_attributes=True)` on all schemas.

### HTMX endpoints (partial HTML responses)
```
GET /analyzer/partials/screener-table
    (same query params as /screener)
→ HTML fragment (screener_row.html partial × N rows)

GET /analyzer/partials/score-card/{symbol}
→ HTML fragment (score_card.html partial)

GET /analyzer/partials/macro-banner
→ HTML fragment (macro_banner.html partial)
```

## Acceptance Criteria

1. All JSON endpoints return correct Pydantic-validated responses
2. `GET /analyzer/screener?signal=BUY` returns only BUY-signal companies
3. Pagination works: `limit=10&offset=10` returns correct slice
4. `GET /analyzer/companies/INVALID` returns 404 (not 500)
5. HTMX partials return HTML (not JSON)
6. `POST /analyzer/scores/trigger` returns immediately (non-blocking)
7. `pytest tests/integration/test_api.py` passes all route tests
8. No ORM model objects leaked to response layer

When done, output:
```
PHASE 10 COMPLETE
Update CLAUDE.md line: Current: **Phase 10 — Complete**
Next: run /phase-11
```
