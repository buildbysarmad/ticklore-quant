# Scoring Model

## Philosophy

- Output is a **composite signal** (BUY / HOLD / SELL), not a price prediction.
- Two scoring tracks: **non-bank** and **bank** (different weights, different metrics).
- All sub-scores normalized to 0–100 before weighting.
- Macro context applies an adjustment multiplier (±10 points max) to the final composite.
- Technical score gates and modifies but does not override the fundamental signal.

---

## Non-Bank Composite Score

### Weights

| Dimension | Weight |
|-----------|--------|
| Quality (profitability) | 30% |
| Valuation | 30% |
| Growth | 25% |
| Health (balance sheet) | 15% |

### Quality Sub-score (30%)

Metrics and direction (higher = better unless noted):

| Metric | Field | Weight within Quality |
|--------|-------|-----------------------|
| ROE | `roe` | 35% |
| ROCE | `roce` | 25% |
| Net Margin | `net_margin` | 25% |
| ROA | `roa` | 15% |

Scoring: rank each metric against KSE-100 universe, convert to percentile (0–100).
Average with weights above.

### Valuation Sub-score (30%)

Lower ratios = better (inverted before scoring):

| Metric | Field | Weight within Valuation |
|--------|-------|------------------------|
| P/E Ratio | `pe_ratio` | 35% |
| P/B Ratio | `pb_ratio` | 30% |
| EV/EBITDA | `ev_ebitda` | 20% |
| Dividend Yield | `dividend_yield` | 15% (higher = better, not inverted) |

Scoring: invert P/E, P/B, EV/EBITDA ranks (lowest ratio = 100th percentile).
Dividend yield rank kept normal.

### Growth Sub-score (25%)

| Metric | Field | Weight within Growth |
|--------|-------|---------------------|
| Revenue Growth YoY | `revenue_growth_yoy` | 40% |
| Earnings Growth YoY | `earnings_growth_yoy` | 40% |
| Revenue Growth Consistency (std dev across 3Y) | computed | 20% |

### Health Sub-score (15%)

| Metric | Field | Weight within Health |
|--------|-------|---------------------|
| Current Ratio | `current_ratio` | 35% |
| Debt/Equity | `debt_to_equity` | 35% (lower = better) |
| Interest Coverage | `interest_coverage` | 30% |

### Derived fundamentals (pkfinance gaps)

pkfinance.info does not publish every column the model expects. On annual
ingest (`app/services/ingest.py`) we derive what we can and leave the rest NULL
(weights renormalize; the UI shows missing metrics honestly):

| Field | Derivation |
|-------|------------|
| `total_liabilities` | `total_assets − total_equity` (None if negative) |
| `debt_to_equity` | `long_term_debt / equity` (LT debt only — understates ST leverage) |
| `roa` | `net_profit / total_assets × 100` |
| `interest_coverage` | ≈ `(pre_tax + interest) / interest` using Income Tax % when available |
| `revenue_growth_yoy` | from consecutive-year revenue when not published |

Still unavailable (stay NULL): `current_ratio`, `ev_ebitda`, `roce`,
`gross_profit` / margins, short-term debt, cash.

---

## Bank Composite Score

Banks use a separate scoring track because standard metrics (P/E, D/E) are not
meaningful for financial institutions.

### Weights

| Dimension | Weight |
|-----------|--------|
| Profitability | 30% |
| Valuation | 25% |
| Asset Quality | 25% |
| Capital & Funding | 20% |

### Profitability Sub-score (30%)

| Metric | Field | Weight |
|--------|-------|--------|
| NIM | `nim` | 40% |
| ROE (from annual_fundamentals) | `roe` | 35% |
| Cost-to-Income (lower = better) | `cost_to_income` | 25% |

### Valuation Sub-score (25%)

| Metric | Field | Weight |
|--------|-------|--------|
| P/B Ratio | `pb_ratio` | 50% |
| P/E Ratio | `pe_ratio` | 30% |
| Dividend Yield | `dividend_yield` | 20% |

### Asset Quality Sub-score (25%)

| Metric | Field | Weight |
|--------|-------|--------|
| NPL Ratio (lower = better) | `npl_ratio` | 55% |
| Provision Coverage (higher = better) | `provision_coverage` | 45% |

### Capital & Funding Sub-score (20%)

| Metric | Field | Weight |
|--------|-------|--------|
| CAR | `car` | 45% |
| CASA Ratio | `casa_ratio` | 35% |
| Advances/Deposits Ratio | computed from `advances`/`deposits` | 20% |

---

## Technical Score Layer

Technical score is computed by `app/analysis/technical.py` and fed into the
composite engine as a modifier, not a standalone dimension.

### Four-Layer Architecture

```
Layer 1: Compute all indicators (pandas-ta in one pass)
         → SMA 20, 50, 100, 200
         → RSI (14)
         → MACD (12, 26, 9)
         → ATR (14)

Layer 2: Classify trend regime
         → BULLISH: price > SMA50 > SMA200
         → BEARISH: price < SMA50 < SMA200
         → NEUTRAL: mixed / ranging

Layer 3: Volume filter (PSX liquidity gate)
         → Modifier only applies if volume > 20-day avg × 0.8
         → Low / unconfirmed volume → technical_modifier = 0 (not a signal-level downgrade)

Layer 4: Technical sub-score (0–100)
         → RSI contribution (30%)
         → Trend regime contribution (40%)
         → MACD contribution (30%)
```

### Technical Impact on Composite

```python
if trend_regime == "BULLISH" and volume_confirmed:
    technical_modifier = +5  # max +5 points on composite
elif trend_regime == "BEARISH" and volume_confirmed:
    technical_modifier = -5  # max -5 points on composite
else:
    technical_modifier = 0   # neutral / unconfirmed = no impact
```

---

## Macro Adjustment

Macro context applies a final ±10 point adjustment (uniform across the universe today — not sector-specific):

```python
# Higher policy rate = tighten valuation multiples
policy_rate_adjustment = -((sbp_rate - 10) / 10) * 5  # -5 pts at 20% rate

# High inflation = growth quality discount
cpi_adjustment = -(cpi_yoy / 20) * 3  # -3 pts at 20% CPI

# PKR weakness vs reference (200) — applied to all companies equally
pkr_adjustment = -((pkr_usd - 200) / 100) * 2

macro_adjustment = clamp(policy_rate_adj + cpi_adj + pkr_adj, -10, +10)
```

---

## Final Signal Thresholds

Stored as two fields on `composite_scores` (never concatenated enums like `STRONG_BUY`):

```
composite_score >= 80  → signal=BUY,  signal_strength=STRONG
composite_score 70–79  → signal=BUY,  signal_strength=MODERATE
composite_score 60–69  → signal=HOLD, signal_strength=WEAK
composite_score 45–59  → signal=HOLD, signal_strength=MODERATE
composite_score 35–44  → signal=SELL, signal_strength=WEAK
composite_score < 35   → signal=SELL, signal_strength=STRONG

# Hygiene override (non-bank and bank when data_quality_score is present):
data_quality_score < SCORE_DATA_QUALITY_MIN → signal=INSUFFICIENT_RELIABLE_DATA
```

UI may format a display label such as `"STRONG BUY"` from `(signal, signal_strength)`.

---

## Pillar coverage + confidence

Every scoring run attaches metadata so the UI never shows a naked number without
trust context.

### `pillar_coverage` (JSONB on `composite_scores`)

Shape produced by `build_pillar_coverage` in the fund scorers:

```json
{
  "quality": {
    "metrics": { "roe": 82.5, "roce": null, "net_margin": 61.0, "roa": 55.0 }
  },
  "valuation": { "metrics": { "pe_ratio": 70.0, "...": "..." } },
  "growth": { "metrics": { "...": "..." } },
  "health": { "metrics": { "current_ratio": null, "debt_to_equity": 40.0, "..." : "..." } }
}
```

Each metric value is its universe percentile (0–100), or `null` when the input
was missing. Banks use profitability / asset_quality / capital pillars instead
of quality / growth / health.

### Confidence tier (`confidence` column)

Computed in `app/analysis/composite.py` from `data_quality_score` + coverage
fraction (share of non-null metrics):

| Tier | Rule |
|------|------|
| `INSUFFICIENT` | `data_quality_score < SCORE_DATA_QUALITY_MIN` (signal overridden) |
| `HIGH` | DQ ≥ 80 and ≥ 75% metrics present |
| `MEDIUM` | DQ ≥ 70 and ≥ 50% metrics present |
| `LOW` | Everything else (or DQ unknown) |

The UI renders a confidence badge next to every score. Drivers
(`app/services/drivers.py`) turn the highest/lowest percentiles into
plain-language reasons ("ROE in top decile", "P/B expensive vs peers").

---

## Ranking

Universe ranking uses the composite score to produce:
- Sector rank (rank within sector)
- Universe rank (rank within full KSE-100 scored universe)

Both stored on `composite_scores` table after each scoring run.
