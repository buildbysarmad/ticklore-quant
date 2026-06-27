# Scrape Company

## Usage
`/scrape-company` — then provide symbol (e.g. ENGRO, HBL, LUCK)

## Instructions for CC

Given symbol `{SYMBOL}`:

1. Verify company exists in `companies` table. If not, add it first.
2. Check if company `is_bank`:
   - Non-bank: run `ingest_company_fundamentals("{SYMBOL}", db)`
   - Bank: run `ingest_company_fundamentals("{SYMBOL}", db)` + trigger PDF job

3. Run `ingest_prices("{SYMBOL}", db)` to pull latest EOD prices

4. After ingest, run `compute_technical_for_symbol("{SYMBOL}", db)` and print result

5. Print summary:
   ```
   Symbol:          {SYMBOL}
   Annual years:    {N}
   Quarterly qtrs:  {N}
   Price rows:      {N} (latest: {date})
   Technical:       {BULLISH/BEARISH/NEUTRAL}, RSI={value}
   ```

## Non-Negotiables
- Check trading hours before scraping. Abort with message if in PSX hours.
- Do not scrape if fundamentals were scraped in the last 24 hours (cache is fresh).
- Print the cache status before any HTTP call.
