# Phase 8 — Bank Metrics (PDF Extraction + Bank Scoring)

Read these files before writing a single line:
- CLAUDE.md
- docs/non-negotiables.md
- docs/data-sources.md (Bank Annual Report PDFs section)
- docs/scoring/scoring.md (Bank Composite Score section)

## Your Task

Two parts:
1. Bank PDF discovery, pdfplumber extraction, OCR fallback via opendataloader
2. Bank-specific scoring engine (Profitability/Valuation/AQ/Capital)

## Part 1 — PDF Extraction

### `app/scrapers/psx_pdf.py`
`async discover_bank_pdfs(symbol: str) -> list[PdfListing]`:
- Queries dps.psx.com.pk announcements endpoint filtered by symbol
- Filters for "Annual Report" in title
- Returns list of `PdfListing(symbol, fiscal_year, pdf_url, announced_date)`

### `app/parsers/pdf_pdfplumber.py`
`extract_bank_metrics_pdf(pdf_path: str, symbol: str, fiscal_year: int) -> BankMetricExtract | None`:
- pdfplumber primary parser
- Follows SBP BPRD Circular 2 standard layout for table location
- Extracts: NIM, NPL ratio, CAR, CASA ratio, Cost-to-Income, NII, Advances, Deposits
- Returns None if table not found (triggers OCR fallback)
- Sets `source = "pdf_pdfplumber"`

### `app/parsers/pdf_ocr_client.py`
`async extract_bank_metrics_ocr(pdf_url: str, symbol: str, fiscal_year: int) -> BankMetricExtract | None`:
- Calls opendataloader satellite at `OPENDATALOADER_URL` (from settings)
- POST request with pdf_url and extraction schema
- Returns parsed BankMetricExtract or None on failure
- Sets `source = "pdf_ocr"`

### `app/services/ingest_service.py` (extend)
`async ingest_bank_pdf(symbol: str, fiscal_year: int, db: AsyncSession)`:
- Creates/updates `pdf_extraction_job` row with status tracking
- Downloads PDF → try pdfplumber → if None → try OCR
- On success: upsert to `bank_metrics`, mark job `done`
- On both failures: mark job `failed`, log error with full context
- Job is idempotent: skip if status=`done` and not forced

## Part 2 — Bank Scoring

### `app/analysis/fundamental_bank.py`
Same pattern as `fundamental_nonbank.py` but:
- Inputs: `BankMetric` rows joined with `AnnualFundamental` (for P/E, P/B, ROE)
- Weights from scoring.md: Profitability 30%, Valuation 25%, AQ 25%, Capital 20%
- Returns `BankFundamentalScore` (same fields as FundamentalScore)

## Acceptance Criteria

1. `discover_bank_pdfs("HBL")` with mocked response → returns PdfListing list
2. `extract_bank_metrics_pdf(fixture_pdf_path)` → returns all 8 bank metrics
3. PDF without standard table → returns None (OCR fallback triggered)
4. OCR fallback called only when pdfplumber returns None
5. `pdf_extraction_job` status transitions: pending → processing → done/failed
6. `score_bank_universe([...])` with bank fixture → returns BankFundamentalScores
7. NPL ratio inverted: lower NPL = higher asset quality score
8. Unit tests for both PDF parsers (fixture files) and bank scorer

When done, output:
```
PHASE 8 COMPLETE
Update CLAUDE.md line: Current: **Phase 8 — Complete**
Next: run /phase-9
```
