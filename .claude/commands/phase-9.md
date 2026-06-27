# Phase 9 — Composite Engine

Read these files before writing a single line:
- CLAUDE.md
- docs/non-negotiables.md
- docs/scoring/scoring.md (Full file — all sections)

## Your Task

Wire all scoring components (fundamental, technical, macro) into a single
composite signal. Persist results to `composite_scores`. Add universe ranking.
Build `scripts/force_rescore.py`.

## Deliverables

### `app/analysis/composite.py`

```python
@dataclass
class CompositeResult:
    company_id: int
    symbol: str
    fiscal_year: int
    scored_at: datetime
    # All sub-scores
    quality_score: float | None
    valuation_score: float | None
    growth_score: float | None
    health_score: float | None
    profitability_score: float | None    # bank only
    asset_quality_score: float | None    # bank only
    capital_score: float | None          # bank only
    technical_score: float | None
    macro_adjustment: float
    composite_score: float
    signal: Literal["BUY", "HOLD", "SELL"]
    signal_strength: Literal["STRONG", "MODERATE", "WEAK"]
    universe_rank: int
    sector_rank: int | None
    sbp_policy_rate: float | None
```

`compute_macro_adjustment(macro: MacroSnapshot | None) -> float`:
- Implements macro adjustment from scoring.md
- Returns float in range [-10, +10]
- Handles None macro gracefully (returns 0.0)

`aggregate_composite(
    fund_score: FundamentalScore | BankFundamentalScore,
    tech_signal: TechnicalSignal | None,
    macro: MacroSnapshot | None,
    is_bank: bool
) -> CompositeResult`:
- Applies technical modifier to fundamental score
- Applies macro adjustment
- Clamps final score to [0, 100]
- Determines signal + strength from thresholds in scoring.md

`rank_universe(results: list[CompositeResult]) -> list[CompositeResult]`:
- Assigns `universe_rank` (1 = highest composite_score)
- Assigns `sector_rank` within each sector group

### `app/services/score_service.py` (complete)
`async run_full_scoring(db: AsyncSession) -> list[CompositeResult]`:
- Loads all active companies
- Loads fundamental scores (call score_universe / score_bank_universe)
- Loads technical signals (call compute_technical_for_symbol for each)
- Loads latest macro snapshot
- Calls aggregate_composite for each company
- Calls rank_universe
- Bulk upserts to composite_scores (keyed on company_id + scored_at date)
- Logs: total_scored, buys, holds, sells, duration_seconds

### `scripts/force_rescore.py`
Standalone script:
- `python scripts/force_rescore.py` → runs full scoring pipeline and prints summary
- `python scripts/force_rescore.py --symbol ENGRO` → scores one company
- `python scripts/force_rescore.py --dry-run` → computes but does not persist

## Acceptance Criteria

1. `aggregate_composite(fund, tech, macro, is_bank=False)` → valid CompositeResult
2. Score 70+ → BUY signal; <45 → SELL signal; 45–69 → HOLD
3. `rank_universe([...])` → rank 1 has highest composite_score
4. `run_full_scoring(db)` with all fixtures → composite_scores rows in DB
5. `force_rescore.py --dry-run` → no DB writes, prints summary table
6. Macro adjustment clamped to [-10, +10]
7. `composite_score` clamped to [0, 100]
8. Unit tests for every threshold boundary (69/70, 44/45)

When done, output:
```
PHASE 9 COMPLETE
Update CLAUDE.md line: Current: **Phase 9 — Complete**
Next: run /phase-10
```
