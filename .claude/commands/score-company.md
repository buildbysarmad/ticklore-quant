# Score Company

## Usage
`/score-company` — then provide symbol (e.g. ENGRO)

## Instructions for CC

Given symbol `{SYMBOL}`:

1. Load latest `annual_fundamental` for the symbol
2. Load latest `bank_metric` if `is_bank = True`
3. Load last 300 `daily_prices` for the symbol
4. Load latest `macro_snapshot`
5. Load full KSE-100 universe fundamentals (for relative ranking)

6. Run scoring:
   - Non-bank: `score_single(fund, universe)` → FundamentalScore
   - Bank: `score_bank_single(fund, bank_metric, universe)` → BankFundamentalScore
   - `compute_technical(prices_df, symbol)` → TechnicalSignal
   - `aggregate_composite(fund_score, tech_signal, macro, is_bank)` → CompositeResult

7. Print detailed breakdown:
   ```
   ═══════════════════════════════════════
   {SYMBOL} — {SIGNAL} ({SIGNAL_STRENGTH})
   ═══════════════════════════════════════
   Composite Score:    {score:.1f}/100
   Universe Rank:      {rank}/{total}
   Sector Rank:        {sector_rank}

   FUNDAMENTAL BREAKDOWN
   ├─ Quality:         {score:.1f}  (weight: 30%)
   ├─ Valuation:       {score:.1f}  (weight: 30%)
   ├─ Growth:          {score:.1f}  (weight: 25%)
   └─ Health:          {score:.1f}  (weight: 15%)

   TECHNICAL
   ├─ Regime:          {BULLISH/BEARISH/NEUTRAL}
   ├─ RSI(14):         {value:.1f}
   ├─ Vol Confirmed:   {yes/no}
   └─ Tech Modifier:   {+/-value}

   MACRO ADJUSTMENT
   ├─ SBP Rate:        {rate:.2f}%
   ├─ CPI YoY:         {cpi:.2f}%
   ├─ PKR/USD:         {rate:.2f}
   └─ Adjustment:      {+/-value}
   ═══════════════════════════════════════
   ```

8. Ask: "Persist this score to composite_scores? (yes/no)"
   - If yes: upsert to composite_scores
   - If no: dry-run only
