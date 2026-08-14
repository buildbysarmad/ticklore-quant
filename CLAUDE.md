# ticklore-quant — Claude Code Master Brief

## What This Project Is

**ticklore-quant** is a standalone Python satellite for deep fundamental analysis
of KSE-100 companies on the Pakistan Stock Exchange (PSX). It produces composite
buy/hold/sell signals backed by fundamentals, technicals, and macro context.

- Separate repo from Ticklore (Next.js/NestJS monorepo on port 28400/28401)
- Runs on port **28402**
- Integrates with Ticklore **optionally** via Nginx reverse proxy at `/analyzer/*`
- Fully standalone-capable without Ticklore running

## Quick Links

- [Architecture & Stack](docs/architecture.md)
- [Database Schema](docs/schema.md)
- [Scoring Model](docs/scoring.md)
- [Data Sources](docs/data-sources.md)
- [Non-Negotiables](docs/non-negotiables.md)

## Current Phase

> **Update this line every time a phase completes.**
> Current: **Phase 12 complete — engine retained; standalone UI is admin-only (Ticklore web is the product surface)**

## UI policy

- **Ticklore web** (`:28400`) is the daily-use surface: screener, swing scanner, fundamentals, portfolio.
- **This repo's HTMX UI** (`:28402/analyzer`) is an operator desk: data health, deep company research, pipeline triggers.
- Swing screener page is **deprecated** — use Ticklore `/scanner` instead. JSON API remains for integrations.

## Tech Stack (Locked)

| Layer | Choice |
|-------|--------|
| API | FastAPI + Uvicorn |
| ORM | SQLAlchemy 2.x (async) |
| Migrations | Alembic |
| Validation | Pydantic v2 |
| Logging | structlog |
| Config | pydantic-settings |
| Scheduling | APScheduler 3.x |
| Data wrangling | pandas, numpy |
| Technical indicators | pandas-ta |
| Quant stats | quantstats |
| Charting | Plotly |
| Frontend | Jinja2 + HTMX |
| PDF parsing | pdfplumber (primary), opendataloader OCR (fallback) |
| PSX price data | psxdata Python library |
| DB | PostgreSQL 15+ |
| Proxy | Nginx |

## Port Convention

```
28400  Ticklore Next.js
28401  Ticklore NestJS
28402  ticklore-quant FastAPI  ← this project
```
