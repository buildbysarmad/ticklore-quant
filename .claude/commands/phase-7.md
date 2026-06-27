# Phase 7 — Fundamental Scoring (Non-Bank)

Read these files before writing a single line:
- CLAUDE.md
- docs/non-negotiables.md
- docs/scoring/scoring.md (Non-Bank section)

## Your Task

Implement the non-bank composite fundamental scorer.
Input: AnnualFundamental rows for universe. Output: FundamentalScore per company.

## Key Design Principle

Scoring is percentile-rank-based across the KSE-100 universe.
A company's score is relative to its peers — not against absolute thresholds.
This means scoring requires the **full universe data**, not just one company.

## Deliverables

### `app/analysis/fundamental_nonbank.py`

```python
@dataclass
class FundamentalScore:
    company_id: int
    symbol: str
    fiscal_year: int
    # Sub-scores (0-100)
    quality_score: float
    valuation_score: float
    growth_score: float
    health_score: float
    fundamental_score: float    # weighted composite
    # Universe context
    universe_size: int
    sector_rank: int | None
    universe_rank: int
```

`score_universe(fundamentals: list[AnnualFundamental]) -> list[FundamentalScore]`:
- Takes ALL non-bank companies' latest annual data at once
- For each metric: compute percentile rank across universe (0–100)
- Invert valuation metrics (P/E, P/B, EV/EBITDA): lowest ratio = 100th percentile
- Weights from scoring.md applied per sub-score
- Handles None values: company excluded from that metric's ranking pool, score is
  median of remaining metrics (do not zero-out companies with missing fields)
- Returns scored list sorted by fundamental_score descending

`score_single(fund: AnnualFundamental, universe: list[AnnualFundamental]) -> FundamentalScore`:
- Scores one company relative to provided universe
- Used for re-scoring without reloading all data

### `app/services/score_service.py` (extend)
`async run_fundamental_scoring(db: AsyncSession) -> list[FundamentalScore]`:
- Loads latest annual fundamental for each active non-bank company
- Calls `score_universe()`
- Returns results (does not persist; Phase 9 handles persistence)

## Acceptance Criteria

1. `score_universe([...])` with 50-company fixture → returns 50 FundamentalScores
2. Company with best ROE/ROCE/margin gets quality_score near 100
3. Company with worst ratios gets quality_score near 0
4. Company with missing P/E field → not excluded, other valuation metrics still scored
5. All fundamental_scores in range 0–100
6. `universe_rank` is 1-indexed, no ties (use scipy rankdata with 'average' method)
7. Unit tests covering: ranking inversion, None handling, weight application

When done, output:
```
PHASE 7 COMPLETE
Update CLAUDE.md line: Current: **Phase 7 — Complete**
Next: run /phase-8
```
