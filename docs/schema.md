# Database Schema

## Overview

All tables use `TIMESTAMPTZ` for datetimes. All FKs are enforced at DB level.
Every table has `created_at` and `updated_at` (auto-updated via trigger).
Indexes on all FK columns and commonly filtered columns.

---

## Tables

### `sectors`

```sql
CREATE TABLE sectors (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(100) NOT NULL UNIQUE,
    slug        VARCHAR(100) NOT NULL UNIQUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

### `companies`

```sql
CREATE TABLE companies (
    id              SERIAL PRIMARY KEY,
    symbol          VARCHAR(20)  NOT NULL UNIQUE,   -- e.g. 'ENGRO'
    name            VARCHAR(200) NOT NULL,
    sector_id       INTEGER      REFERENCES sectors(id),
    is_bank         BOOLEAN      NOT NULL DEFAULT FALSE,
    is_active       BOOLEAN      NOT NULL DEFAULT TRUE,
    listed_on       DATE,
    shares_outstanding BIGINT,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_companies_sector_id ON companies(sector_id);
CREATE INDEX idx_companies_is_bank   ON companies(is_bank);
```

### `annual_fundamentals`

```sql
CREATE TABLE annual_fundamentals (
    id                  SERIAL PRIMARY KEY,
    company_id          INTEGER NOT NULL REFERENCES companies(id),
    fiscal_year         INTEGER NOT NULL,              -- e.g. 2024
    -- Balance Sheet
    total_assets        NUMERIC(20,4),
    total_equity        NUMERIC(20,4),
    total_liabilities   NUMERIC(20,4),
    long_term_debt      NUMERIC(20,4),
    short_term_debt     NUMERIC(20,4),
    cash_equivalents    NUMERIC(20,4),
    retained_earnings   NUMERIC(20,4),
    -- Income Statement
    revenue             NUMERIC(20,4),
    gross_profit        NUMERIC(20,4),
    operating_profit    NUMERIC(20,4),
    net_profit          NUMERIC(20,4),
    interest_expense    NUMERIC(20,4),
    tax_expense         NUMERIC(20,4),
    -- Per Share
    eps                 NUMERIC(12,4),
    dps                 NUMERIC(12,4),
    book_value_per_share NUMERIC(12,4),
    shares_outstanding  BIGINT,
    -- Valuation
    pe_ratio            NUMERIC(10,4),
    pb_ratio            NUMERIC(10,4),
    ev_ebitda           NUMERIC(10,4),
    dividend_yield      NUMERIC(10,4),
    -- Profitability
    roe                 NUMERIC(10,4),
    roce                NUMERIC(10,4),
    roa                 NUMERIC(10,4),
    net_margin          NUMERIC(10,4),
    operating_margin    NUMERIC(10,4),
    gross_margin        NUMERIC(10,4),
    -- Health
    current_ratio       NUMERIC(10,4),
    debt_to_equity      NUMERIC(10,4),
    interest_coverage   NUMERIC(10,4),
    -- Growth (YoY computed on ingest)
    revenue_growth_yoy  NUMERIC(10,4),
    earnings_growth_yoy NUMERIC(10,4),
    -- Meta
    source              VARCHAR(50) NOT NULL DEFAULT 'pkfinance',
    scraped_at          TIMESTAMPTZ NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (company_id, fiscal_year)
);
CREATE INDEX idx_annual_fund_company_id  ON annual_fundamentals(company_id);
CREATE INDEX idx_annual_fund_fiscal_year ON annual_fundamentals(fiscal_year);
```

### `quarterly_fundamentals`

```sql
CREATE TABLE quarterly_fundamentals (
    id              SERIAL PRIMARY KEY,
    company_id      INTEGER NOT NULL REFERENCES companies(id),
    fiscal_year     INTEGER NOT NULL,
    quarter         SMALLINT NOT NULL CHECK (quarter BETWEEN 1 AND 4),
    -- Core quarterly fields (subset of annual)
    revenue         NUMERIC(20,4),
    net_profit      NUMERIC(20,4),
    eps             NUMERIC(12,4),
    gross_margin    NUMERIC(10,4),
    operating_margin NUMERIC(10,4),
    net_margin      NUMERIC(10,4),
    -- QoQ growth
    revenue_growth_qoq  NUMERIC(10,4),
    earnings_growth_qoq NUMERIC(10,4),
    -- Meta
    source          VARCHAR(50) NOT NULL DEFAULT 'pkfinance',
    scraped_at      TIMESTAMPTZ NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (company_id, fiscal_year, quarter)
);
CREATE INDEX idx_qtr_fund_company_id ON quarterly_fundamentals(company_id);
```

### `bank_metrics`

```sql
CREATE TABLE bank_metrics (
    id                  SERIAL PRIMARY KEY,
    company_id          INTEGER NOT NULL REFERENCES companies(id),
    fiscal_year         INTEGER NOT NULL,
    -- Profitability
    nim                 NUMERIC(10,4),   -- Net Interest Margin %
    nii                 NUMERIC(20,4),   -- Net Interest Income (PKR)
    cost_to_income      NUMERIC(10,4),   -- Cost-to-Income Ratio %
    -- Asset Quality
    npl_ratio           NUMERIC(10,4),   -- NPL / Gross Advances %
    provision_coverage  NUMERIC(10,4),
    -- Capital & Funding
    car                 NUMERIC(10,4),   -- Capital Adequacy Ratio %
    casa_ratio          NUMERIC(10,4),   -- CASA / Total Deposits %
    advances            NUMERIC(20,4),   -- Total Advances (PKR)
    deposits            NUMERIC(20,4),   -- Total Deposits (PKR)
    -- Source
    source              VARCHAR(50) NOT NULL,   -- 'pdf_pdfplumber' | 'pdf_ocr'
    pdf_url             TEXT,
    extracted_at        TIMESTAMPTZ NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (company_id, fiscal_year)
);
CREATE INDEX idx_bank_metrics_company_id ON bank_metrics(company_id);
```

### `daily_prices`

```sql
CREATE TABLE daily_prices (
    id              BIGSERIAL PRIMARY KEY,
    company_id      INTEGER NOT NULL REFERENCES companies(id),
    date            DATE    NOT NULL,
    open            NUMERIC(12,4),
    high            NUMERIC(12,4),
    low             NUMERIC(12,4),
    close           NUMERIC(12,4) NOT NULL,
    volume          BIGINT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (company_id, date)
);
CREATE INDEX idx_daily_prices_company_id ON daily_prices(company_id);
CREATE INDEX idx_daily_prices_date       ON daily_prices(date);
```

### `macro_snapshots`

```sql
CREATE TABLE macro_snapshots (
    id              SERIAL PRIMARY KEY,
    snapshot_date   DATE    NOT NULL UNIQUE,
    sbp_policy_rate NUMERIC(6,4),    -- % e.g. 22.00
    cpi_yoy         NUMERIC(6,4),    -- % YoY CPI inflation
    cpi_mom         NUMERIC(6,4),    -- % MoM CPI
    pkr_usd         NUMERIC(10,4),   -- PKR per 1 USD
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

### `composite_scores`

```sql
CREATE TABLE composite_scores (
    id                  SERIAL PRIMARY KEY,
    company_id          INTEGER NOT NULL REFERENCES companies(id),
    scored_at           TIMESTAMPTZ NOT NULL,
    fiscal_year         INTEGER NOT NULL,
    -- Sub-scores (0–100 each)
    -- Non-bank
    quality_score       NUMERIC(6,2),
    valuation_score     NUMERIC(6,2),
    growth_score        NUMERIC(6,2),
    health_score        NUMERIC(6,2),
    -- Bank-specific (NULL for non-banks)
    profitability_score NUMERIC(6,2),
    asset_quality_score NUMERIC(6,2),
    capital_score       NUMERIC(6,2),
    -- Shared
    technical_score     NUMERIC(6,2),
    macro_adjustment    NUMERIC(6,2),
    composite_score     NUMERIC(6,2) NOT NULL,
    signal              VARCHAR(30)  NOT NULL
                        CHECK (signal IN ('BUY','HOLD','SELL','INSUFFICIENT_RELIABLE_DATA')),
    signal_strength     VARCHAR(10)  CHECK (signal_strength IN ('STRONG','MODERATE','WEAK')),
    data_quality_score  NUMERIC(6,2),
    -- Per-pillar metric percentiles; null value = metric missing from source
    pillar_coverage     JSONB,
    -- HIGH | MEDIUM | LOW | INSUFFICIENT
    confidence          VARCHAR(12),
    universe_rank       INTEGER,
    sector_rank         INTEGER,
    -- Snapshot of macro at score time
    sbp_policy_rate     NUMERIC(6,4),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (company_id, scored_at)
);
CREATE INDEX idx_composite_scores_company_id ON composite_scores(company_id);
CREATE INDEX idx_composite_scores_signal     ON composite_scores(signal);
```

Added in migration `p13_trustworthy_signals` (`pillar_coverage`, `confidence`).

### `watchlist_items`

Single-user watchlist. Snapshots score/signal at add time so the UI can show
delta without replaying history.

```sql
CREATE TABLE watchlist_items (
    id              SERIAL PRIMARY KEY,
    company_id      INTEGER NOT NULL REFERENCES companies(id),
    added_at        TIMESTAMPTZ NOT NULL,
    score_at_add    NUMERIC(6,2),
    signal_at_add   VARCHAR(30),
    note            TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (company_id)
);
```

### `pdf_extraction_jobs`

```sql
CREATE TABLE pdf_extraction_jobs (
    id              SERIAL PRIMARY KEY,
    company_id      INTEGER NOT NULL REFERENCES companies(id),
    fiscal_year     INTEGER NOT NULL,
    pdf_url         TEXT    NOT NULL,
    status          VARCHAR(20) NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','processing','done','failed','ocr_fallback')),
    parser_used     VARCHAR(30),     -- 'pdfplumber' | 'ocr'
    error_message   TEXT,
    attempts        SMALLINT NOT NULL DEFAULT 0,
    last_attempted_at TIMESTAMPTZ,
    completed_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (company_id, fiscal_year)
);
CREATE INDEX idx_pdf_jobs_status     ON pdf_extraction_jobs(status);
CREATE INDEX idx_pdf_jobs_company_id ON pdf_extraction_jobs(company_id);
```

---

## Alembic Migration Naming Convention

```
p1_<description>   Phase 1 migrations
p2_<description>   Phase 2 migrations
...
```

Example: `p1_initial_schema`, `p2_add_bank_metrics`
