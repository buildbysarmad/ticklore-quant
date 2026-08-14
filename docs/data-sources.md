# Data Sources

## pkfinance.info (Primary Fundamentals)

- **Type:** Paid personal subscription — authenticated session scraping
- **Rate limit:** Minimum 3s between requests; prefer 5s
- **Cache strategy:** Every successful response cached to DB immediately.
  Never re-fetch if cache is fresh (annual: 90 days; quarterly: 30 days).
- **Scraping window:** Only outside PSX trading hours (avoid 09:30–15:30 PKT)

### URL Patterns

```
Annual fundamentals:     /kse/fundamentals/{SYMBOL}
Quarterly fundamentals:  /kse/fundamentals_research/{SYMBOL}
OHLCV history:           /kse/symbol_history/{SYMBOL}
Company metadata:        /kse/companydetails/{SYMBOL}
```

### Annual Fields (~33 fields scraped)

**Balance Sheet:** Total Assets, Total Equity, Total Liabilities, Long-term Debt,
Short-term Debt, Cash & Equivalents, Retained Earnings

**Income Statement:** Revenue, Gross Profit, Operating Profit (EBIT), Net Profit,
EPS, DPS, Interest Expense, Tax Expense

**Per Share Data:** Book Value per Share, Price-to-Book, Shares Outstanding

**Valuation Ratios:** P/E, P/B, EV/EBITDA (where available), Dividend Yield

**Profitability:** ROE, ROCE, ROA, Net Margin, Operating Margin, Gross Margin

**Growth Metrics:** Revenue Growth YoY, Earnings Growth YoY

**Health:** Current Ratio, Debt/Equity, Interest Coverage

---

## dps.psx.com.pk (EOD Price Data)

- **Library:** `psxdata` Python library (preferred over custom scraper)
- **Coverage:** ~5 years of OHLCV history per symbol
- **Endpoint:** `dps.psx.com.pk/timeseries/eod/{SYMBOL}`
- **Also used for:** Bank annual report PDF discovery via announcements endpoint
- **Cache strategy:** Daily prices cached after first fetch; only delta-fetch
  new dates

---

## SBP (State Bank of Pakistan — Policy Rate)

- **URL:** `https://www.sbp.org.pk/monetary/` (scrape the policy rate table)
- **Cadence:** Check monthly; policy rate changes are infrequent
- **Fields:** Policy rate %, effective date

---

## PBS (Pakistan Bureau of Statistics — CPI)

- **URL:** `https://www.pbs.gov.pk/` (CPI monthly release page)
- **Fields:** CPI YoY %, CPI MoM %, release date
- **Cadence:** Monthly fetch after PBS publishes

---

## SBP M2M Exchange Rate (PKR/USD)

- **Source:** State Bank of Pakistan exchange-rate page (`SBP_FX_URL` in constants)
- **Fields:** M2M revaluation rate (PKR per USD), as-of date
- **Cadence:** Daily fetch (09:00 PKT scheduler job)
- **Note:** Earlier docs referenced frankfurter.app; the live scraper uses SBP M2M.

---

## Bank Annual Report PDFs (opendataloader OCR fallback)

- **Discovery:** dps.psx.com.pk announcements endpoint filtered by bank symbols
  and "Annual Report" keyword
- **Primary parser:** pdfplumber (machine-readable PDFs)
- **Fallback parser:** opendataloader OCR satellite (scanned PDFs)
- **Standard:** SBP BPRD Circular 2 layout for key bank metrics
- **Fields extracted:** NIM, NPL ratio, CAR, CASA ratio, Cost-to-Income, NII,
  Advances, Deposits

---

## Data Freshness Matrix

| Source | Cadence | Cache TTL |
|--------|---------|-----------|
| pkfinance annual | Annual (post-June results season) | 90 days |
| pkfinance quarterly | Quarterly | 30 days |
| PSX EOD prices | Daily (post-close) | Permanent (append-only) |
| SBP policy rate | Monthly check | Until next MPC decision |
| PBS CPI | Monthly | 30 days |
| PKR/USD | Daily | 24 hours |
| Bank PDFs | Annual | Permanent after extract |

---

## Symbol Universe

- **Scope:** KSE-100 index constituents
- **Banks:** Included with full v2 metrics (NIM, NPL, CAR, CASA, NII)
- **Symbol list seed:** `scripts/seed_companies.py` seeds from dps.psx or
  pkfinance company list on first run
