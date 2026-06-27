# Phase Map

## Overview

12 phases. Complete each fully before starting the next. No phase bleeding.
Use the slash commands in `.claude/commands/` to start each phase in CC.

| Phase | Name | Deliverable |
|-------|------|-------------|
| 1 | Project Scaffold | Repo structure, pyproject.toml, settings, logging, DB engine |
| 2 | DB Models & Migrations | All SQLAlchemy models, Alembic setup, p1 migration |
| 3 | pkfinance Scraper | Auth session, rate limiter, annual + quarterly parsers |
| 4 | PSX Price Data | psxdata integration, EOD ingestion, backfill script |
| 5 | Macro Data | SBP, PBS, frankfurter.app fetchers, macro_snapshots |
| 6 | Technical Indicators | pandas-ta 4-layer architecture, trend regime, volume gate |
| 7 | Fundamental Scoring | Non-bank scoring engine (Quality/Valuation/Growth/Health) |
| 8 | Bank Metrics | PDF discovery, pdfplumber parser, OCR fallback, bank scoring |
| 9 | Composite Engine | Signal aggregation, macro adjustment, universe ranking |
| 10 | FastAPI Routes | All API routes, Pydantic response schemas, health endpoint |
| 11 | HTMX UI | Jinja2 templates, screener, company detail, charts |
| 12 | Scheduler & Nginx | APScheduler jobs, Nginx config, full integration smoke test |

## Phase Detail Files

- [Phase 1](phase-01-scaffold.md)
- [Phase 2](phase-02-db-models.md)
- [Phase 3](phase-03-pkfinance-scraper.md)
- [Phase 4](phase-04-psx-price-data.md)
- [Phase 5](phase-05-macro-data.md)
- [Phase 6](phase-06-technical-indicators.md)
- [Phase 7](phase-07-fundamental-scoring.md)
- [Phase 8](phase-08-bank-metrics.md)
- [Phase 9](phase-09-composite-engine.md)
- [Phase 10](phase-10-fastapi-routes.md)
- [Phase 11](phase-11-htmx-ui.md)
- [Phase 12](phase-12-scheduler-nginx.md)
