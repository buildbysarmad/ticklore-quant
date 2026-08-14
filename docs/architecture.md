# Architecture

## Directory Layout

```
ticklore-quant/
├── CLAUDE.md
├── docs/
│   ├── architecture.md              # This file
│   ├── data-sources.md
│   ├── non-negotiables.md
│   ├── schema.md
│   └── scoring.md
├── alembic/
│   ├── env.py
│   └── versions/                    # p2_initial_schema … p13_trustworthy_signals
├── app/
│   ├── main.py                      # FastAPI app factory + scheduler lifecycle
│   ├── core/
│   │   ├── config.py                # pydantic-settings BaseSettings
│   │   ├── constants.py
│   │   ├── logging.py
│   │   ├── db.py                    # SQLAlchemy async engine + session
│   │   ├── formatting.py            # Jinja number filters (PKR, %, x)
│   │   └── templates.py             # Jinja2Templates + filter registration
│   ├── models/                      # SQLAlchemy ORM models
│   │   ├── company.py
│   │   ├── sector.py
│   │   ├── annual_fundamental.py
│   │   ├── quarterly_fundamental.py
│   │   ├── bank_metric.py
│   │   ├── daily_price.py
│   │   ├── macro_snapshot.py
│   │   ├── composite_score.py       # includes pillar_coverage + confidence
│   │   ├── watchlist_item.py        # single-user watchlist
│   │   └── pdf_extraction_job.py
│   ├── schemas/                     # Pydantic v2 (no ORM imports)
│   │   ├── company.py               # includes CompanySearchItem
│   │   ├── fundamental.py
│   │   ├── price.py
│   │   ├── score.py                 # ScreenerRow, ChangesResponse, confidence
│   │   └── watchlist.py
│   ├── scrapers/
│   │   ├── pkfinance.py             # authenticated fundamentals
│   │   ├── psx_prices.py            # EOD via psxdata
│   │   ├── psx_pdf.py               # bank annual-report PDF discovery
│   │   └── macro.py                 # SBP policy, PBS CPI, SBP M2M FX
│   ├── parsers/
│   │   ├── pkfinance.py
│   │   ├── pdf_pdfplumber.py
│   │   └── pdf_ocr_client.py
│   ├── analysis/                    # Scoring (no DB writes)
│   │   ├── technical.py
│   │   ├── fundamental_nonbank.py   # Quality/Valuation/Growth/Health + coverage
│   │   ├── fundamental_bank.py
│   │   ├── insights.py
│   │   └── composite.py             # signal + confidence tier
│   ├── services/
│   │   ├── ingest.py                # scrape → derive → upsert (annual + quarterly)
│   │   ├── score_service.py
│   │   ├── report_service.py        # screener, changes, coverage report
│   │   ├── drivers.py               # pillar_coverage → plain-language drivers
│   │   ├── watchlist_service.py
│   │   └── insights_service.py
│   ├── api/                         # FastAPI routes under /analyzer
│   │   ├── router.py
│   │   ├── pages.py                 # Today, Screener, Watchlist, Compare, …
│   │   ├── partials.py              # HTMX fragments
│   │   ├── companies.py             # JSON + HTML company terminal
│   │   ├── screener.py
│   │   ├── scores.py
│   │   ├── changes.py
│   │   ├── watchlist.py
│   │   ├── insights.py
│   │   ├── pipeline.py
│   │   └── health.py
│   ├── templates/
│   │   ├── base.html                # top nav + global search + market strip
│   │   ├── pages/
│   │   │   ├── today.html           # Decision desk (home)
│   │   │   ├── screener.html
│   │   │   ├── company.html
│   │   │   ├── watchlist.html
│   │   │   ├── compare.html
│   │   │   ├── insights.html
│   │   │   └── pipeline.html        # Data Health admin
│   │   ├── partials/
│   │   │   ├── _macros.html         # signal / confidence badges
│   │   │   ├── market_strip.html
│   │   │   ├── search_results.html
│   │   │   ├── screener_rows.html
│   │   │   ├── screener_why.html
│   │   │   ├── coverage_report.html
│   │   │   ├── watchlist_*.html
│   │   │   └── insights_*.html
│   │   └── errors/
│   └── static/
│       ├── css/main.css             # Signal Desk design system
│       └── js/htmx.min.js
├── scheduler/jobs.py
├── tests/
├── nginx/ticklore-quant.conf
├── scripts/
│   ├── seed_companies.py
│   ├── force_rescore.py
│   └── smoke_test.py
├── .env.example
├── alembic.ini
├── pyproject.toml
└── requirements.txt
```

## Information Architecture (UI)

| Route | Page | Job |
|-------|------|-----|
| `/analyzer/` | Today | What changed + conviction ideas with drivers |
| `/analyzer/screener` | Screener | Adaptive bank/non-bank columns, confidence, expand-why |
| `/analyzer/companies/{symbol}` | Company terminal | Verdict, drivers, score history, fundamentals, fair value |
| `/analyzer/watchlist` | Watchlist | Personal picks with delta since add |
| `/analyzer/compare` | Compare | Side-by-side with typeahead |
| `/analyzer/insights` | Insights | CAGR, Pareto, allocation, fair-value models |
| `/analyzer/pipeline` | Data Health | Pipeline jobs + field-coverage report |

Global chrome: sticky top nav, symbol typeahead (`GET /analyzer/companies/search` / HTMX search partial), market strip (macro + freshness).

## Request Flow

```
Browser / HTMX partial request
        │
        ▼
   Nginx :28402  (optional)
        │
        ▼
   FastAPI app/api/router.py  (prefix: /analyzer)
        │
        ▼
   app/services/  (orchestration)
     ├── reads from PostgreSQL via SQLAlchemy async session
     └── returns typed dicts / Pydantic schemas
        │
        ▼
   Jinja2 template render → HTML fragment → HTMX swaps into DOM
```

## API Surface (selected)

### JSON

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/analyzer/health` | Liveness + scored company count |
| GET | `/analyzer/scores/latest` | Scoring-run summary |
| POST | `/analyzer/scores/trigger` | Background full rescore (JSON) |
| GET | `/analyzer/screener` | Paginated screener rows |
| GET | `/analyzer/companies` | Company list |
| GET | `/analyzer/companies/search?q=` | Symbol/name typeahead |
| GET | `/analyzer/companies/{symbol}` | Detail (JSON or HTML by Accept) |
| GET | `/analyzer/companies/{symbol}/scores` | Score history |
| GET | `/analyzer/companies/{symbol}/prices` | OHLCV |
| GET | `/analyzer/companies/{symbol}/fundamentals` | Annual + quarterly |
| GET | `/analyzer/changes` | Signal flips + top movers |
| GET/POST/DELETE | `/analyzer/watchlist` | Single-user watchlist CRUD |
| GET | `/analyzer/insights/*` | CAGR, Pareto, allocation, valuation |
| GET | `/analyzer/pipeline/status` | Table counts |
| GET | `/analyzer/scheduler/jobs` | Registered cron jobs |

### HTMX partials (HTML)

`/analyzer/partials/market-strip`, `search`, `screener-table`, `screener-why/{symbol}`,
`compare-panel`, `coverage-report`, `watchlist-*`, `insights-*`.

## Async Strategy

- FastAPI routes are all `async def`.
- SQLAlchemy uses `AsyncSession` with `asyncpg` driver.
- Scrapers use `httpx.AsyncClient` with rate limiting via `asyncio.sleep`.
- APScheduler starts with the app lifespan; jobs run on the asyncio loop.

## Nginx Integration

ticklore-quant runs as a standalone service on port **28402**. The Nginx block in
`nginx/ticklore-quant.conf` is added to Ticklore's existing Nginx config when
integration is desired. The app is fully functional without it.

```nginx
location /analyzer/ {
    proxy_pass http://127.0.0.1:28402/analyzer/;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

## Ticklore JSON contract

Ticklore (NestJS) consumes this service via:

| Purpose | Mechanism |
|---------|-----------|
| Scores / screener / universe summary | Direct read of this Postgres (`QUANT_DB_URL` on Ticklore) |
| Rescore trigger | `POST /analyzer/scores/trigger` → `{ "status": "triggered", "job_id": "..." }` |
| Valuation | `GET /analyzer/insights/valuation/{symbol}` |
| CAGR | `GET /analyzer/insights/cagr/{symbol}` |
| Scoring-run summary | `GET /analyzer/scores/latest` |

Pipeline HTMX triggers (`POST /analyzer/pipeline/trigger/{macro,prices,fundamentals,rescore,sync-companies}`) return HTML for the quant UI. NestJS must use `/analyzer/scores/trigger` for JSON rescoring.

Signal contract stored on `composite_scores`:
- `signal`: `BUY` | `HOLD` | `SELL` | `INSUFFICIENT_RELIABLE_DATA`
- `signal_strength`: `STRONG` | `MODERATE` | `WEAK`
- `confidence`: `HIGH` | `MEDIUM` | `LOW` | `INSUFFICIENT`
- `pillar_coverage`: JSONB of per-pillar metric percentiles (null = missing)
