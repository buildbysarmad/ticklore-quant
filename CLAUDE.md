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
- [Database Schema](docs/schema/schema.md)
- [Scoring Model](docs/scoring/scoring.md)
- [Data Sources](docs/data-sources.md)
- [Phase Map](docs/phases/README.md)
- [Non-Negotiables](docs/non-negotiables.md)

## Current Phase

> **Update this line every time a phase completes.**
> Current: **Phase 4 — Complete**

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
