# Phase 11 — HTMX UI

Read these files before writing a single line:
- CLAUDE.md
- docs/non-negotiables.md
- docs/architecture.md

## Your Task

Build the complete Jinja2 + HTMX frontend. No React. No JS bundler.
All interactivity via HTMX attributes hitting the partial endpoints from Phase 10.
Design: data-dense, dark-mode finance aesthetic. Think terminal-adjacent, not consumer SaaS.

## Pages

### `templates/base.html`
- Dark background (#0d0d0d or similar), monospace/tabular font for numbers
- Sidebar: logo, nav links (Dashboard, Screener, Compare)
- Macro banner (HTMX auto-refresh every 60s hitting `/partials/macro-banner`)
- htmx.min.js loaded from `/analyzer/static/js/`
- No external CDN dependencies in production

### `templates/pages/index.html` — Dashboard
- Top signal summary cards: BUY count / HOLD count / SELL count
- Latest scoring run timestamp
- Top 5 BUY signals table (HTMX-refreshable)
- Macro snapshot panel: policy rate, CPI, PKR/USD with change indicator

### `templates/pages/screener.html` — KSE-100 Screener
- Filter bar: Signal (BUY/HOLD/SELL), Sector dropdown, Bank toggle, Min Score slider
- Results table with columns: Rank, Symbol, Name, Sector, Signal badge,
  Composite Score, Quality, Valuation, Growth, Health, Last Close, Scored At
- HTMX: filter changes → hx-get to `/partials/screener-table` → swap table body
- Row click → navigate to company detail page

### `templates/pages/company.html` — Company Detail
- Header: symbol, name, sector, signal badge (BUY/HOLD/SELL with color)
- Score breakdown: horizontal bar chart via Plotly (inline) or CSS bars
- Fundamental table: last 5 years of key metrics
- Technical section: trend regime badge, RSI, MACD values
- Price chart: Plotly OHLCV candlestick (data from `/companies/{symbol}/prices`)
- Macro adjustment panel

### `templates/pages/compare.html` — Side-by-Side
- Symbol search inputs (2 companies)
- Side-by-side metric table (delta column showing difference)
- Radar chart comparing sub-scores (Plotly)

### `templates/partials/`
- `score_card.html` — compact signal card for a single company
- `screener_row.html` — single table row for screener
- `chart_container.html` — Plotly chart div wrapper with loading state
- `macro_banner.html` — top banner showing current macro context

## Signal Badge Colors
```
BUY    → green (#00c853)
HOLD   → amber (#ffc107)
SELL   → red (#f44336)
STRONG → solid fill
WEAK   → outlined
```

## Acceptance Criteria

1. `GET /analyzer/` returns rendered dashboard HTML
2. `GET /analyzer/screener` renders screener with full company list
3. Changing signal filter → HTMX swaps table without page reload
4. `GET /analyzer/companies/ENGRO` renders company detail with Plotly chart
5. Plotly charts render from API data (not hardcoded)
6. Macro banner shows current SBP rate, CPI, PKR/USD
7. All pages render without JS errors in browser console
8. Static assets served correctly at `/analyzer/static/`

When done, output:
```
PHASE 11 COMPLETE
Update CLAUDE.md line: Current: **Phase 11 — Complete**
Next: run /phase-12
```
