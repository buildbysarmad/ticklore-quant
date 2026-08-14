"""Composite scoring engine: wire fundamental, technical, and macro signals.

Aggregates sub-scores from all three scoring layers into a single composite
score (0–100) and produces a BUY / HOLD / SELL signal with strength qualifier.
Also performs universe and sector ranking over a batch of results.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

import structlog
from scipy.stats import rankdata

from app.analysis.fundamental_bank import BankFundamentalScore
from app.analysis.fundamental_nonbank import FundamentalScore
from app.analysis.technical import TechnicalSignal
from app.models.macro_snapshot import MacroSnapshot

_log = structlog.get_logger(__name__)

# ── Signal thresholds (from scoring.md) ────────────────────────────────────────
_BUY_THRESHOLD: float = 70.0
_SELL_THRESHOLD: float = 45.0
_STRONG_BUY_THRESHOLD: float = 80.0
_WEAK_HOLD_THRESHOLD: float = 60.0
_WEAK_SELL_THRESHOLD: float = 35.0

# ── Macro adjustment formula constants (from scoring.md) ───────────────────────
# Policy rate: -((sbp_rate - 10) / 10) * 5  →  -5 pts at 20% rate
_POLICY_RATE_BASELINE: float = 10.0   # percent — neutral rate
_POLICY_RATE_SCALE: float = 10.0      # denominator for normalization
_POLICY_RATE_MAX_ADJ: float = 5.0     # absolute max contribution (pts)

# CPI: -(cpi_yoy / 20) * 3  →  -3 pts at 20% YoY CPI
_CPI_SCALE: float = 20.0              # denominator for normalization
_CPI_MAX_ADJ: float = 3.0             # absolute max contribution (pts)

# PKR/USD: uniform penalty for currency weakness
# Each 100-unit depreciation above a reference rate deducts 2 points.
# Reference: 200 PKR/USD represents a moderate-rate environment.
_PKR_REFERENCE: float = 200.0         # PKR per USD baseline
_PKR_SCALE: float = 100.0             # depreciation units per penalty step
_PKR_MAX_ADJ: float = 2.0             # absolute max contribution (pts)

# Macro adjustment hard clamp
_MACRO_ADJ_MIN: float = -10.0
_MACRO_ADJ_MAX: float = 10.0

# Composite score bounds
_SCORE_MIN: float = 0.0
_SCORE_MAX: float = 100.0


@dataclass
class CompositeResult:
    """Full composite result for one company after all scoring layers are applied."""

    company_id: int
    symbol: str
    fiscal_year: int
    scored_at: datetime
    # Non-bank sub-scores (None for bank companies)
    quality_score: float | None
    valuation_score: float | None
    growth_score: float | None
    health_score: float | None
    # Bank-specific sub-scores (None for non-bank companies)
    profitability_score: float | None
    asset_quality_score: float | None
    capital_score: float | None
    # Shared layers
    technical_score: float | None
    macro_adjustment: float
    composite_score: float
    signal: Literal["BUY", "HOLD", "SELL", "INSUFFICIENT_RELIABLE_DATA"]
    signal_strength: Literal["STRONG", "MODERATE", "WEAK"]
    universe_rank: int
    sector_rank: int | None
    sbp_policy_rate: float | None
    # Data quality score (0-100); None only when scorer did not compute it.
    # Below settings.SCORE_DATA_QUALITY_MIN → signal is INSUFFICIENT_RELIABLE_DATA.
    data_quality_score: float | None
    # Per-pillar metric percentiles from the fundamental scorer (JSON-persisted).
    pillar_coverage: dict[str, Any] = field(default_factory=dict)
    # Confidence tier derived from data quality + metric coverage.
    confidence: Literal["HIGH", "MEDIUM", "LOW", "INSUFFICIENT"] = "LOW"
    # Internal field used for sector grouping; not persisted to composite_scores
    sector_id: int | None = field(default=None, repr=False)


# ── Helpers ────────────────────────────────────────────────────────────────────

def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _determine_signal_and_strength(
    score: float,
) -> tuple[Literal["BUY", "HOLD", "SELL"], Literal["STRONG", "MODERATE", "WEAK"]]:
    """Map a composite score to (signal, signal_strength) per scoring.md thresholds.

    Thresholds:
        score >= 80  → BUY  / STRONG
        score 70–79  → BUY  / MODERATE
        score 60–69  → HOLD / WEAK
        score 45–59  → HOLD / MODERATE
        score 35–44  → SELL / WEAK
        score < 35   → SELL / STRONG

    Args:
        score: Composite score in [0, 100].

    Returns:
        (signal, signal_strength) tuple.
    """
    if score >= _BUY_THRESHOLD:
        signal: Literal["BUY", "HOLD", "SELL"] = "BUY"
        strength: Literal["STRONG", "MODERATE", "WEAK"] = (
            "STRONG" if score >= _STRONG_BUY_THRESHOLD else "MODERATE"
        )
    elif score >= _SELL_THRESHOLD:
        signal = "HOLD"
        strength = "WEAK" if score >= _WEAK_HOLD_THRESHOLD else "MODERATE"
    else:
        signal = "SELL"
        strength = "STRONG" if score < _WEAK_SELL_THRESHOLD else "WEAK"

    return signal, strength


def compute_coverage_fraction(pillar_coverage: dict[str, Any]) -> float:
    """Fraction of expected fundamental metrics that were present (0.0–1.0).

    Counts non-None metric percentiles across all pillars in the coverage
    payload. Returns 0.0 for an empty payload.
    """
    total = 0
    present = 0
    for pillar in pillar_coverage.values():
        metrics: dict[str, Any] = pillar.get("metrics", {}) if isinstance(pillar, dict) else {}
        for value in metrics.values():
            total += 1
            if value is not None:
                present += 1
    return present / total if total else 0.0


def compute_confidence_tier(
    data_quality_score: float | None,
    pillar_coverage: dict[str, Any],
    *,
    dq_min: float,
) -> Literal["HIGH", "MEDIUM", "LOW", "INSUFFICIENT"]:
    """Map data quality + metric coverage to a UI-facing confidence tier.

    INSUFFICIENT — data quality below the hard signal threshold (score suppressed)
    HIGH        — dq ≥ 80 and ≥ 75% of expected metrics present
    MEDIUM      — dq ≥ 70 and ≥ 50% of expected metrics present
    LOW         — everything else (score shown, but treat with caution)
    """
    if data_quality_score is None:
        return "LOW"
    if data_quality_score < dq_min:
        return "INSUFFICIENT"
    coverage = compute_coverage_fraction(pillar_coverage)
    if data_quality_score >= 80.0 and coverage >= 0.75:
        return "HIGH"
    if data_quality_score >= 70.0 and coverage >= 0.5:
        return "MEDIUM"
    return "LOW"


# ── Public API ─────────────────────────────────────────────────────────────────

def compute_macro_adjustment(macro: MacroSnapshot | None) -> float:
    """Compute the macro context adjustment in the range [-10, +10].

    Implements the three-component formula from scoring.md:
      1. Policy rate adjustment: higher SBP rate compresses valuations
      2. CPI adjustment:         high inflation discounts growth quality
      3. PKR adjustment:         currency weakness penalizes import costs

    All three are summed and clamped to [-10, +10].

    Args:
        macro: Latest MacroSnapshot, or None if macro data is unavailable.

    Returns:
        Float in [-10.0, +10.0]. Returns 0.0 when macro is None.
    """
    if macro is None:
        _log.debug("composite.macro_adjustment.no_data")
        return 0.0

    policy_adj: float = 0.0
    cpi_adj: float = 0.0
    pkr_adj: float = 0.0

    if macro.sbp_policy_rate is not None:
        sbp_rate = float(macro.sbp_policy_rate)
        policy_adj = -((sbp_rate - _POLICY_RATE_BASELINE) / _POLICY_RATE_SCALE) * _POLICY_RATE_MAX_ADJ

    if macro.cpi_yoy is not None:
        cpi_yoy = float(macro.cpi_yoy)
        cpi_adj = -(cpi_yoy / _CPI_SCALE) * _CPI_MAX_ADJ

    if macro.pkr_usd is not None:
        pkr_usd = float(macro.pkr_usd)
        # Positive when PKR has depreciated above reference; negative otherwise
        pkr_adj = -((pkr_usd - _PKR_REFERENCE) / _PKR_SCALE) * _PKR_MAX_ADJ

    raw = policy_adj + cpi_adj + pkr_adj
    result = _clamp(raw, _MACRO_ADJ_MIN, _MACRO_ADJ_MAX)

    _log.debug(
        "composite.macro_adjustment.computed",
        policy_adj=round(policy_adj, 4),
        cpi_adj=round(cpi_adj, 4),
        pkr_adj=round(pkr_adj, 4),
        raw=round(raw, 4),
        clamped=round(result, 4),
    )

    return result


def aggregate_composite(
    fund_score: FundamentalScore | BankFundamentalScore,
    tech_signal: TechnicalSignal | None,
    macro: MacroSnapshot | None,
    *,
    is_bank: bool,
    sector_id: int | None = None,
) -> CompositeResult:
    """Combine fundamental, technical, and macro inputs into a CompositeResult.

    Computation:
      composite = fundamental_score + technical_modifier + macro_adjustment
      composite = clamp(composite, 0, 100)

    Args:
        fund_score:  FundamentalScore (non-bank) or BankFundamentalScore (bank).
        tech_signal: TechnicalSignal from the price history, or None if
                     insufficient data.
        macro:       Latest MacroSnapshot for macro adjustment, or None.
        is_bank:     True if fund_score is a BankFundamentalScore.
        sector_id:   Sector ID for later sector-rank grouping (not persisted).

    Returns:
        CompositeResult with all fields populated.
    """
    from app.core.config import settings

    macro_adj = compute_macro_adjustment(macro)
    technical_modifier = tech_signal.technical_modifier if tech_signal is not None else 0.0
    technical_score = tech_signal.technical_score if tech_signal is not None else None

    raw_composite = fund_score.fundamental_score + technical_modifier + macro_adj
    composite_score = round(_clamp(raw_composite, _SCORE_MIN, _SCORE_MAX), 4)

    # Both bank and non-bank scorers attach data_quality_score and pillar_coverage.
    data_quality_score: float | None = getattr(fund_score, "data_quality_score", None)
    pillar_coverage: dict[str, Any] = getattr(fund_score, "pillar_coverage", None) or {}
    confidence = compute_confidence_tier(
        data_quality_score,
        pillar_coverage,
        dq_min=settings.SCORE_DATA_QUALITY_MIN,
    )

    # Override signal when data quality is insufficient — no buy/sell rating issued.
    if data_quality_score is not None and data_quality_score < settings.SCORE_DATA_QUALITY_MIN:
        signal: Literal["BUY", "HOLD", "SELL", "INSUFFICIENT_RELIABLE_DATA"] = "INSUFFICIENT_RELIABLE_DATA"
        signal_strength: Literal["STRONG", "MODERATE", "WEAK"] = "MODERATE"
        _log.warning(
            "composite.insufficient_data_quality",
            symbol=fund_score.symbol,
            data_quality_score=data_quality_score,
            threshold=settings.SCORE_DATA_QUALITY_MIN,
            composite_score=composite_score,
        )
    else:
        signal, signal_strength = _determine_signal_and_strength(composite_score)

    sbp_policy_rate: float | None = (
        float(macro.sbp_policy_rate)
        if macro is not None and macro.sbp_policy_rate is not None
        else None
    )

    if is_bank:
        bank = fund_score  # type: ignore[assignment]
        quality_score = None
        valuation_score = getattr(bank, "valuation_score", None)
        growth_score = None
        health_score = None
        profitability_score = getattr(bank, "profitability_score", None)
        asset_quality_score = getattr(bank, "asset_quality_score", None)
        capital_score = getattr(bank, "capital_score", None)
    else:
        nonbank = fund_score  # type: ignore[assignment]
        quality_score = getattr(nonbank, "quality_score", None)
        valuation_score = getattr(nonbank, "valuation_score", None)
        growth_score = getattr(nonbank, "growth_score", None)
        health_score = getattr(nonbank, "health_score", None)
        profitability_score = None
        asset_quality_score = None
        capital_score = None

    _log.info(
        "composite.aggregate",
        symbol=fund_score.symbol,
        fundamental=fund_score.fundamental_score,
        tech_modifier=technical_modifier,
        macro_adj=macro_adj,
        composite_score=composite_score,
        signal=signal,
        signal_strength=signal_strength,
    )

    return CompositeResult(
        company_id=fund_score.company_id,
        symbol=fund_score.symbol,
        fiscal_year=fund_score.fiscal_year,
        scored_at=datetime.now(timezone.utc),
        quality_score=quality_score,
        valuation_score=valuation_score,
        growth_score=growth_score,
        health_score=health_score,
        profitability_score=profitability_score,
        asset_quality_score=asset_quality_score,
        capital_score=capital_score,
        technical_score=technical_score,
        macro_adjustment=round(macro_adj, 4),
        composite_score=composite_score,
        signal=signal,
        signal_strength=signal_strength,
        universe_rank=0,    # filled by rank_universe
        sector_rank=None,   # filled by rank_universe
        sbp_policy_rate=sbp_policy_rate,
        data_quality_score=data_quality_score,
        pillar_coverage=pillar_coverage,
        confidence=confidence,
        sector_id=sector_id,
    )


def rank_universe(results: list[CompositeResult]) -> list[CompositeResult]:
    """Assign universe_rank and sector_rank to each CompositeResult in-place.

    Universe rank: 1 = highest composite_score across all results.
    Sector rank:   1 = highest composite_score within the same sector_id.
                   None when sector_id is not available.

    Tied scores receive the average rank (scipy 'average' method).

    Args:
        results: List of CompositeResult objects to rank.

    Returns:
        The same list (mutated in-place) sorted by composite_score descending.
    """
    import numpy as np

    if not results:
        return results

    scores = np.array([r.composite_score for r in results], dtype=float)

    # Universe ranks (negate so highest score = rank 1)
    universe_ranks = rankdata(-scores, method="average")
    for i, r in enumerate(results):
        r.universe_rank = int(round(universe_ranks[i]))

    # Sector ranks
    sector_groups: dict[int, list[int]] = {}
    for i, r in enumerate(results):
        if r.sector_id is not None:
            sector_groups.setdefault(r.sector_id, []).append(i)

    for indices in sector_groups.values():
        sector_scores = np.array([results[j].composite_score for j in indices], dtype=float)
        sector_ranks = rankdata(-sector_scores, method="average")
        for k, idx in enumerate(indices):
            results[idx].sector_rank = int(round(sector_ranks[k]))

    results.sort(key=lambda r: r.composite_score, reverse=True)

    _log.info(
        "composite.rank_universe.complete",
        total=len(results),
        top_symbol=results[0].symbol if results else None,
        top_score=results[0].composite_score if results else None,
    )

    return results
