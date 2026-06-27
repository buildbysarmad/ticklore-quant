# Architecture

## Directory Layout

```
ticklore-quant/
├── CLAUDE.md                        # CC master brief (always read first)
├── .claude/
│   └── commands/                    # Custom CC slash commands
│       ├── phase-1.md
│       ├── phase-2.md
│       ├── phase-3.md
│       ├── phase-4.md
│       ├── phase-5.md
│       ├── phase-6.md
│       ├── phase-7.md
│       ├── phase-8.md
│       ├── phase-9.md
│       ├── phase-10.md
│       ├── phase-11.md
│       ├── phase-12.md
│       ├── new-migration.md
│       ├── scrape-company.md
│       └── score-company.md
├── docs/
│   ├── architecture.md              # This file
│   ├── data-sources.md
│   ├── non-negotiables.md
│   ├── phases/
│   │   ├── README.md                # Phase map overview
│   │   ├── phase-01-scaffold.md
│   │   ├── phase-02-db-models.md
│   │   ├── phase-03-pkfinance-scraper.md
│   │   ├── phase-04-psx-price-data.md
│   │   ├── phase-05-macro-data.md
│   │   ├── phase-06-technical-indicators.md
│   │   ├── phase-07-fundamental-scoring.md
│   │   ├── phase-08-bank-metrics.md
│   │   ├── phase-09-composite-engine.md
│   │   ├── phase-10-fastapi-routes.md
│   │   ├── phase-11-htmx-ui.md
│   │   └── phase-12-scheduler-nginx.md
│   ├── schema/
│   │   └── schema.md
│   └── scoring/
│       └── scoring.md
├── alembic/
│   ├── env.py
│   ├── script.py.mako
│   └── versions/
├── app/
│   ├── __init__.py
│   ├── main.py                      # FastAPI app factory
│   ├── core/
│   │   ├── __init__.py
│   │   ├── config.py                # pydantic-settings BaseSettings
│   │   ├── constants.py             # UPPER_SNAKE_CASE constants
│   │   ├── logging.py               # structlog setup
│   │   └── db.py                    # SQLAlchemy async engine + session
│   ├── models/                      # SQLAlchemy ORM models
│   │   ├── __init__.py
│   │   ├── base.py                  # DeclarativeBase + TimestampMixin
│   │   ├── company.py
│   │   ├── sector.py
│   │   ├── annual_fundamental.py
│   │   ├── quarterly_fundamental.py
│   │   ├── bank_metric.py
│   │   ├── daily_price.py
│   │   ├── macro_snapshot.py
│   │   ├── composite_score.py
│   │   └── pdf_extraction_job.py
│   ├── schemas/                     # Pydantic v2 schemas (no ORM imports)
│   │   ├── __init__.py
│   │   ├── company.py
│   │   ├── fundamental.py
│   │   ├── bank.py
│   │   ├── price.py
│   │   ├── macro.py
│   │   └── score.py
│   ├── scrapers/                    # HTTP + parsing only
│   │   ├── __init__.py
│   │   ├── base.py                  # RateLimitedSession base class
│   │   ├── pkfinance.py             # pkfinance.info authenticated scraper
│   │   ├── psx_pdf.py               # bank annual report PDF discovery
│   │   └── macro.py                 # SBP, PBS, frankfurter.app
│   ├── parsers/                     # Raw response → typed dict
│   │   ├── __init__.py
│   │   ├── pkfinance_annual.py
│   │   ├── pkfinance_quarterly.py
│   │   ├── pdf_pdfplumber.py        # machine-readable PDF parser
│   │   └── pdf_ocr_client.py        # opendataloader OCR fallback client
│   ├── analysis/                    # Scoring + signal logic (no DB writes)
│   │   ├── __init__.py
│   │   ├── technical.py             # pandas-ta indicators + trend regime
│   │   ├── fundamental_nonbank.py   # Quality/Valuation/Growth/Health
│   │   ├── fundamental_bank.py      # Profitability/Valuation/AQ/Capital
│   │   ├── macro_context.py         # Macro adjustment factors
│   │   └── composite.py            # Final signal aggregation
│   ├── services/                    # Orchestration (scrapers + analysis + DB)
│   │   ├── __init__.py
│   │   ├── ingest_service.py        # Pull data → parse → persist
│   │   ├── score_service.py         # Load data → score → persist
│   │   └── report_service.py        # Assemble view data for routes
│   ├── api/                         # FastAPI routes
│   │   ├── __init__.py
│   │   ├── router.py                # Main router with /analyzer prefix
│   │   ├── companies.py
│   │   ├── screener.py
│   │   ├── scores.py
│   │   └── health.py
│   ├── templates/                   # Jinja2 + HTMX templates
│   │   ├── base.html
│   │   ├── partials/
│   │   │   ├── score_card.html
│   │   │   ├── screener_row.html
│   │   │   ├── chart_container.html
│   │   │   └── macro_banner.html
│   │   ├── pages/
│   │   │   ├── index.html           # Dashboard
│   │   │   ├── company.html         # Company detail
│   │   │   ├── screener.html        # KSE-100 screener
│   │   │   └── compare.html         # Side-by-side comparison
│   │   └── errors/
│   │       ├── 404.html
│   │       └── 500.html
│   └── static/
│       ├── css/
│       │   └── main.css
│       └── js/
│           └── htmx.min.js
├── scheduler/
│   ├── __init__.py
│   └── jobs.py                      # APScheduler job definitions
├── tests/
│   ├── conftest.py
│   ├── unit/
│   │   ├── scrapers/
│   │   ├── parsers/
│   │   └── analysis/
│   └── integration/
│       ├── test_db.py
│       └── test_api.py
├── nginx/
│   └── ticklore-quant.conf          # Nginx location block for /analyzer/*
├── scripts/
│   ├── seed_companies.py            # One-time KSE-100 company list seed
│   ├── backfill_prices.py           # Historical EOD price backfill
│   └── force_rescore.py             # Trigger full rescore manually
├── .env.example
├── .gitignore
├── alembic.ini
├── pyproject.toml                   # Project metadata + tool config
├── requirements.txt                 # Pinned production deps
└── requirements-dev.txt             # Dev/test deps
```

## Request Flow

```
Browser / HTMX partial request
        │
        ▼
   Nginx :28402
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

## Async Strategy

- FastAPI routes are all `async def`.
- SQLAlchemy uses `AsyncSession` with `asyncpg` driver.
- Scrapers use `httpx.AsyncClient` with rate limiting via `asyncio.sleep`.
- APScheduler runs in a separate thread pool to avoid blocking the event loop.

## Nginx Integration

ticklore-quant runs as a standalone service. The Nginx block in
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
