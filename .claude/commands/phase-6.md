# Phase 6 — Technical Indicators

Read these files before writing a single line:
- CLAUDE.md
- docs/non-negotiables.md
- docs/scoring/scoring.md (Technical Score Layer section)

## Your Task

Implement the four-layer technical analysis architecture using pandas-ta.
Input: daily_prices rows for a symbol. Output: TechnicalSignal with sub-score.

## Architecture (from scoring.md)

```
Layer 1: pandas-ta one-pass compute
         → SMA 20, 50, 100, 200
         → RSI(14)
         → MACD(12, 26, 9)
         → ATR(14)

Layer 2: Trend regime classification
         → BULLISH / BEARISH / NEUTRAL

Layer 3: Volume confirmation gate
         → volume > 20-day avg × 0.8

Layer 4: Technical sub-score (0–100)
         → RSI: 30% weight
         → Trend regime: 40% weight
         → MACD: 30% weight
```

## Deliverables

### `app/analysis/technical.py`

```python
@dataclass
class TechnicalSignal:
    symbol: str
    as_of_date: date
    trend_regime: Literal["BULLISH", "BEARISH", "NEUTRAL"]
    volume_confirmed: bool
    rsi: float | None
    macd_line: float | None
    macd_signal: float | None
    macd_hist: float | None
    sma_20: float | None
    sma_50: float | None
    sma_100: float | None
    sma_200: float | None
    atr: float | None
    technical_score: float          # 0-100
    technical_modifier: float       # -5 to +5, for composite engine
```

`compute_technical(prices_df: pd.DataFrame, symbol: str) -> TechnicalSignal`:
- `prices_df` has columns: date, open, high, low, close, volume (sorted ascending)
- Minimum 200 rows required for SMA200; returns None signal if insufficient data
- pandas-ta: `df.ta.sma(length=20)`, `df.ta.rsi()`, `df.ta.macd()`, `df.ta.atr()`
  all in one pass using `df.ta.strategy("common")` or explicit multi-call
- Trend regime logic:
  ```python
  if close > sma50 > sma200:
      regime = "BULLISH"
  elif close < sma50 < sma200:
      regime = "BEARISH"
  else:
      regime = "NEUTRAL"
  ```
- Volume gate: `current_vol > vol_sma20 * 0.8`
- RSI scoring: RSI 40–60 = 50pts, >60 trending up = up to 80pts, <40 = below 30pts
- MACD scoring: positive hist + rising = high; negative + falling = low
- Regime scoring: BULLISH=80, NEUTRAL=50, BEARISH=20
- Final modifier: BULLISH+confirmed=+5, BEARISH+confirmed=-5, else 0

### `app/services/score_service.py` (initial)
`async compute_technical_for_symbol(symbol: str, db: AsyncSession) -> TechnicalSignal | None`:
- Loads last 300 daily_price rows for symbol from DB
- Converts to DataFrame
- Calls `compute_technical()`
- Returns signal (does not persist yet; persistence happens in Phase 9)

## Acceptance Criteria

1. `compute_technical(df)` with 250-row fixture → returns TechnicalSignal
2. `compute_technical(df)` with <200 rows → returns None (insufficient data)
3. BULLISH regime correctly classified from fixture
4. Volume gate: low-volume fixture → `volume_confirmed = False`
5. `technical_score` is in range 0–100
6. `technical_modifier` is in range -5 to +5
7. All unit tests pass with fixture DataFrames (no DB needed)

When done, output:
```
PHASE 6 COMPLETE
Update CLAUDE.md line: Current: **Phase 6 — Complete**
Next: run /phase-7
```
