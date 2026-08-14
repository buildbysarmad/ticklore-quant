"""Non-bank fundamental scoring: percentile-rank composite scorer for KSE-100.

All sub-scores are normalized to 0–100 via percentile ranking across the full
universe before weighting.  Missing metrics are excluded from their ranking
pool; sub-scores use renormalized weighted averages over available metrics so
no company is zeroed out for sparse data.

Pre-scoring gates (checked before any percentile math):
  NEG_EQUITY          – total_equity < 0 (balance-sheet insolvent)
  BELOW_REV_FLOOR     – revenue < SCORE_MIN_REVENUE (shell / non-operating)
  MISSING_REVENUE     – revenue is NULL (non-banks must have operating revenue)
  MARGIN_IMPLAUSIBLE  – net_margin outside [SCORE_MIN_NET_MARGIN_PCT, SCORE_MAX_NET_MARGIN_PCT]
  TOO_MANY_MISSING    – more than SCORE_MAX_MISSING_CORE_RATIOS of the 5 core ratios are NULL

All rejected companies are emitted as structured log events and excluded from
the returned list; they receive no composite score.

Companies that pass the gates but have low data quality receive a
data_quality_score < SCORE_DATA_QUALITY_MIN; their signal is overridden to
INSUFFICIENT_RELIABLE_DATA by the composite layer.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import numpy as np
import structlog
from scipy.stats import rankdata

from app.models.annual_fundamental import AnnualFundamental

_log = structlog.get_logger(__name__)

# ── Top-level dimension weights ────────────────────────────────────────────────
_QUALITY_W: float = 0.30
_VALUATION_W: float = 0.30
_GROWTH_W: float = 0.25
_HEALTH_W: float = 0.15

# ── Quality metric weights (all higher = better) ───────────────────────────────
_QUALITY_METRIC_WEIGHTS: dict[str, float] = {
    "roe": 0.35,
    "roce": 0.25,
    "net_margin": 0.25,
    "roa": 0.15,
}

# ── Valuation metric weights ───────────────────────────────────────────────────
_VALUATION_METRIC_WEIGHTS: dict[str, float] = {
    "pe_ratio": 0.35,      # lower = better (inverted)
    "pb_ratio": 0.30,      # lower = better (inverted)
    "ev_ebitda": 0.20,     # lower = better (inverted)
    "dividend_yield": 0.15,  # higher = better (not inverted)
}
_VALUATION_INVERTED: frozenset[str] = frozenset({"pe_ratio", "pb_ratio", "ev_ebitda"})

# ── Growth metric weights ──────────────────────────────────────────────────────
_GROWTH_METRIC_WEIGHTS: dict[str, float] = {
    "revenue_growth_yoy": 0.40,
    "earnings_growth_yoy": 0.40,
    "revenue_growth_consistency": 0.20,  # lower std dev = better (inverted)
}

# ── Health metric weights ──────────────────────────────────────────────────────
_HEALTH_METRIC_WEIGHTS: dict[str, float] = {
    "current_ratio": 0.35,      # higher = better
    "debt_to_equity": 0.35,     # lower = better (inverted)
    "interest_coverage": 0.30,  # higher = better
}
_HEALTH_INVERTED: frozenset[str] = frozenset({"debt_to_equity"})

# ── Hard-disqualifier gate ─────────────────────────────────────────────────────
# Core ratios checked for completeness.  "Missing" = _to_float() returns None.
_CORE_RATIOS: tuple[str, ...] = ("roe", "roa", "debt_to_equity", "current_ratio", "net_margin")


class RejectionReason(str, enum.Enum):
    """Machine-readable reason a company was excluded before scoring."""
    NEG_EQUITY = "NEG_EQUITY"
    BELOW_REV_FLOOR = "BELOW_REV_FLOOR"
    MISSING_REVENUE = "MISSING_REVENUE"
    MARGIN_IMPLAUSIBLE = "MARGIN_IMPLAUSIBLE"
    TOO_MANY_MISSING = "TOO_MANY_MISSING"


@dataclass
class FundamentalScore:
    """Composite fundamental score for one non-bank company."""

    company_id: int
    symbol: str
    fiscal_year: int
    # Sub-scores (0–100)
    quality_score: float
    valuation_score: float
    growth_score: float
    health_score: float
    fundamental_score: float    # weighted composite
    # Data quality (0–100): completeness + plausibility + recency.
    # Below settings.SCORE_DATA_QUALITY_MIN → composite layer emits INSUFFICIENT_RELIABLE_DATA.
    data_quality_score: float
    # Universe context
    universe_size: int
    sector_rank: int | None
    universe_rank: int
    # Per-pillar metric percentiles (None = metric missing from source data).
    # Shape: {"quality": {"metrics": {"roe": 82.5, "roce": None, ...}}, ...}
    # Persisted as JSON so the UI can show what each score is actually based on.
    pillar_coverage: dict[str, Any] = field(default_factory=dict)


# ── Internal helpers ───────────────────────────────────────────────────────────

def _to_float(val: Decimal | float | int | None) -> float | None:
    """Safely convert any numeric type to float; return None for null/NaN."""
    if val is None:
        return None
    try:
        f = float(val)  # type: ignore[arg-type]
        return None if np.isnan(f) else f
    except (TypeError, ValueError):
        return None


def _percentile_ranks(values: np.ndarray, *, invert: bool = False) -> np.ndarray:
    """Convert a float array to 0–100 percentile ranks using scipy 'average' method.

    Ranking is performed only over non-NaN entries; NaN inputs receive NaN output.
    Maps rank 1 → 0.0, rank n → 100.0 linearly (or the inverse when invert=True).
    When the valid pool has exactly one element it receives 50.0.

    Args:
        values: 1-D float array (may contain NaN).
        invert: If True, lowest raw value receives the highest percentile (100).

    Returns:
        Array of the same length with percentiles or NaN.
    """
    result = np.full(len(values), np.nan, dtype=float)
    valid_mask = ~np.isnan(values)
    n_valid = int(valid_mask.sum())

    if n_valid == 0:
        return result

    valid_values = values[valid_mask]

    if n_valid == 1:
        result[valid_mask] = 50.0
        return result

    ranks = rankdata(valid_values, method="average")  # 1-indexed floats
    percentiles = (ranks - 1.0) / (n_valid - 1.0) * 100.0  # [0, 100]

    if invert:
        percentiles = 100.0 - percentiles

    result[valid_mask] = percentiles
    return result


def _weighted_subscore(
    metric_percentiles: dict[str, float | None],
    weights: dict[str, float],
) -> float:
    """Weighted average sub-score with renormalized weights for available metrics.

    Companies with missing metrics are not penalized; the remaining metrics'
    weights are renormalized to sum to 1.0.  Falls back to 50.0 if every metric
    is missing.

    Args:
        metric_percentiles: Mapping of metric name → percentile (0–100) or None.
        weights:            Full weight mapping for this sub-score dimension.

    Returns:
        Weighted average in [0, 100].
    """
    available: list[tuple[float, float]] = []
    for metric, weight in weights.items():
        val = metric_percentiles.get(metric)
        if val is not None and not np.isnan(val):
            available.append((val, weight))

    if not available:
        return 50.0

    total_weight = sum(w for _, w in available)
    return sum(v * w for v, w in available) / total_weight


def build_pillar_coverage(
    pillar_metric_percentiles: dict[str, dict[str, float | None]],
) -> dict[str, Any]:
    """Build the pillar_coverage JSON payload from per-pillar metric percentiles.

    Percentiles are rounded to 1 decimal; missing metrics stay None so the UI
    can distinguish "scored low" from "no data".
    """
    coverage: dict[str, Any] = {}
    for pillar, metrics in pillar_metric_percentiles.items():
        coverage[pillar] = {
            "metrics": {
                m: (round(v, 1) if v is not None else None) for m, v in metrics.items()
            }
        }
    return coverage


def _build_consistency_array(
    records: list[AnnualFundamental],
    company_history: dict[int, list[AnnualFundamental]],
) -> np.ndarray:
    """Compute revenue growth consistency (std dev of YoY growth) per company.

    Requires ≥ 2 years of revenue_growth_yoy data.  Returns NaN if only one
    year is available (e.g., when score_universe() is called with the latest
    annual row per company only).

    Lower std dev = more consistent growth = better.  The caller inverts the
    percentile rank so that consistent companies score higher.

    Args:
        records:         Latest AnnualFundamental per company (ordered list).
        company_history: All available fundamentals keyed by company_id.

    Returns:
        1-D float array parallel to records, NaN where < 2 data points.
    """
    result = np.full(len(records), np.nan, dtype=float)
    for i, record in enumerate(records):
        history = company_history.get(record.company_id, [])
        growth_vals = [
            _to_float(h.revenue_growth_yoy)
            for h in history
            if _to_float(h.revenue_growth_yoy) is not None
        ]
        if len(growth_vals) >= 2:
            result[i] = float(np.std(growth_vals, ddof=1))
    return result


# ── Gate and sanitization helpers ─────────────────────────────────────────────

def _check_hard_disqualifiers(
    record,
    *,
    min_revenue: float,
    max_net_margin_pct: float,
    min_net_margin_pct: float,
    max_missing_core_ratios: int,
) -> RejectionReason | None:
    """Return the first RejectionReason that fires, or None if the record passes.

    Checks are ordered by severity (most disqualifying first):
      1. NEG_EQUITY:         total_equity < 0
      2. MISSING_REVENUE:   revenue is NULL (non-operating / misclassified financial)
      3. BELOW_REV_FLOOR:    revenue < min_revenue
      4. MARGIN_IMPLAUSIBLE: net_margin outside plausible band
      5. TOO_MANY_MISSING:   more than max_missing_core_ratios of _CORE_RATIOS are NULL
    """
    equity = _to_float(getattr(record, "total_equity", None))
    if equity is not None and equity < 0:
        return RejectionReason.NEG_EQUITY

    revenue = _to_float(getattr(record, "revenue", None))
    if revenue is None:
        return RejectionReason.MISSING_REVENUE
    if revenue < min_revenue:
        return RejectionReason.BELOW_REV_FLOOR

    net_margin = _to_float(getattr(record, "net_margin", None))
    if net_margin is not None and not (min_net_margin_pct <= net_margin <= max_net_margin_pct):
        return RejectionReason.MARGIN_IMPLAUSIBLE

    missing = sum(
        1 for attr in _CORE_RATIOS
        if _to_float(getattr(record, attr, None)) is None
    )
    if missing > max_missing_core_ratios:
        return RejectionReason.TOO_MANY_MISSING

    return None


def _is_one_off_earnings(record, *, ratio: float) -> bool:
    """Return True when net_profit is implausibly large relative to revenue.

    Triggers when |net_profit| > ratio * |revenue| and both values are non-zero,
    indicating a non-operating event (revaluation, write-back, asset disposal).
    When True, the composite layer excludes pe_ratio and earnings_growth_yoy
    from scoring for that company.
    """
    net_profit = _to_float(getattr(record, "net_profit", None))
    revenue = _to_float(getattr(record, "revenue", None))
    if net_profit is None or revenue is None or revenue == 0:
        return False
    return abs(net_profit) > ratio * abs(revenue)


def _winsorize(values: np.ndarray, *, lower_pct: float, upper_pct: float) -> np.ndarray:
    """Clip non-NaN values in *values* to the [lower_pct, upper_pct] percentile range.

    Percentiles are computed only over the valid (non-NaN) subset.  NaN entries
    are left unchanged.  When fewer than 2 valid entries exist, returns a copy
    of the input unchanged.

    Args:
        values:    1-D float array (may contain NaN).
        lower_pct: Lower clipping percentile (e.g. 1.0 for 1st percentile).
        upper_pct: Upper clipping percentile (e.g. 99.0 for 99th percentile).

    Returns:
        New array with outliers clipped to the percentile bounds.
    """
    result = values.copy()
    valid_mask = ~np.isnan(values)
    valid_vals = values[valid_mask]
    if len(valid_vals) < 2:
        return result
    lo = float(np.percentile(valid_vals, lower_pct))
    hi = float(np.percentile(valid_vals, upper_pct))
    result[valid_mask] = np.clip(valid_vals, lo, hi)
    return result


def _compute_data_quality_score(
    record,
    *,
    is_one_off: bool,
    margin_implausible: bool,
    current_year: int,
) -> float:
    """Compute a 0–100 data-quality score for one record.

    Three components (weights: 50 / 30 / 20):
      Completeness (0–50): fraction of _CORE_RATIOS that are non-NULL.
      Plausibility (0–30): 30 if no one-off earnings and margin is plausible.
      Recency     (0–20): decays linearly from 20 (current year) to 0 (5+ years old).

    Args:
        record:            Fund record (duck-typed; must have .fiscal_year).
        is_one_off:        True if one-off earnings were detected.
        margin_implausible:True if net_margin is outside the plausible band.
        current_year:      UTC year at scoring time.

    Returns:
        Float in [0.0, 100.0].
    """
    core_present = sum(
        1 for attr in _CORE_RATIOS
        if _to_float(getattr(record, attr, None)) is not None
    )
    completeness = (core_present / len(_CORE_RATIOS)) * 50.0

    plausibility = 0.0 if (is_one_off or margin_implausible) else 30.0

    years_old = max(0, current_year - record.fiscal_year)
    recency = max(0.0, 20.0 * (1.0 - years_old / 5.0))

    return min(100.0, completeness + plausibility + recency)


# ── Public API ─────────────────────────────────────────────────────────────────

def score_universe(
    fundamentals: list[AnnualFundamental],
    company_metadata: dict[int, tuple[str, int | None]] | None = None,
) -> list[FundamentalScore]:
    """Score all non-bank companies in the universe via percentile-rank methodology.

    Each metric is ranked across the full universe.  Sub-scores are computed as
    renormalized weighted averages of available metric percentiles.  Inverted
    metrics (lower raw value = better) have their percentile ranks flipped.

    Multiple AnnualFundamental rows per company are accepted; only the row with
    the highest fiscal_year is used for scoring (but all years are used to
    compute revenue_growth_consistency when available).

    Args:
        fundamentals:     AnnualFundamental rows for the universe to be scored.
                          Typically one per company (latest fiscal year).
        company_metadata: Optional mapping company_id → (symbol, sector_id).
                          Symbol defaults to str(company_id) when not supplied.

    Returns:
        List of FundamentalScore objects sorted by fundamental_score descending.
    """
    from app.core.config import settings

    if not fundamentals:
        _log.warning("fundamental_nonbank.score_universe.empty_input")
        return []

    # ── Resolve latest row per company and build history map ──────────────────
    company_latest: dict[int, AnnualFundamental] = {}
    company_history: dict[int, list[AnnualFundamental]] = {}

    for f in fundamentals:
        company_history.setdefault(f.company_id, []).append(f)
        if (
            f.company_id not in company_latest
            or f.fiscal_year > company_latest[f.company_id].fiscal_year
        ):
            company_latest[f.company_id] = f

    all_latest: list[AnnualFundamental] = list(company_latest.values())

    _log.info("fundamental_nonbank.score_universe.start", universe_size=len(all_latest))

    # ── Gate 1: Hard disqualifiers — fail-fast, no score computed ─────────────
    records: list[AnnualFundamental] = []
    for record in all_latest:
        sym = (company_metadata or {}).get(record.company_id, (str(record.company_id), None))[0]
        reason = _check_hard_disqualifiers(
            record,
            min_revenue=settings.SCORE_MIN_REVENUE,
            max_net_margin_pct=settings.SCORE_MAX_NET_MARGIN_PCT,
            min_net_margin_pct=settings.SCORE_MIN_NET_MARGIN_PCT,
            max_missing_core_ratios=settings.SCORE_MAX_MISSING_CORE_RATIOS,
        )
        if reason is not None:
            _log.warning(
                "fundamental_nonbank.gate_rejected",
                symbol=sym,
                company_id=record.company_id,
                fiscal_year=record.fiscal_year,
                gate=reason.value,
                total_equity=_to_float(getattr(record, "total_equity", None)),
                revenue=_to_float(getattr(record, "revenue", None)),
                net_margin=_to_float(getattr(record, "net_margin", None)),
            )
        else:
            records.append(record)

    rejected_count = len(all_latest) - len(records)
    if rejected_count:
        _log.info(
            "fundamental_nonbank.gate_summary",
            total_input=len(all_latest),
            rejected=rejected_count,
            scoring=len(records),
        )

    n = len(records)
    if n == 0:
        _log.warning("fundamental_nonbank.score_universe.all_rejected")
        return []

    # ── Gate 2: One-off earnings detection — per-company flags ────────────────
    # Marks companies where |net_profit| > ratio * |revenue|.
    # For these companies, pe_ratio and earnings_growth_yoy are masked to NaN
    # before percentile ranking so they cannot inflate valuation/growth scores.
    current_year = datetime.now(timezone.utc).year
    meta = company_metadata or {}

    one_off_flags: list[bool] = []
    margin_implausible_flags: list[bool] = []
    for record in records:
        one_off = _is_one_off_earnings(record, ratio=settings.SCORE_ONE_OFF_EARNINGS_RATIO)
        one_off_flags.append(one_off)
        nm = _to_float(getattr(record, "net_margin", None))
        margin_implausible_flags.append(
            nm is not None and not (
                settings.SCORE_MIN_NET_MARGIN_PCT <= nm <= settings.SCORE_MAX_NET_MARGIN_PCT
            )
        )
        if one_off:
            sym = meta.get(record.company_id, (str(record.company_id), None))[0]
            _log.info(
                "fundamental_nonbank.one_off_earnings",
                symbol=sym,
                fiscal_year=record.fiscal_year,
                net_profit=_to_float(getattr(record, "net_profit", None)),
                revenue=_to_float(getattr(record, "revenue", None)),
            )

    # ── Extract raw metric arrays (float or NaN) ───────────────────────────────
    def _extract(attr: str) -> np.ndarray:
        vals: list[float] = []
        for r in records:
            f = _to_float(getattr(r, attr, None))
            vals.append(f if f is not None else np.nan)
        return np.array(vals, dtype=float)

    # ── Gate 3: Mask one-off earnings metrics before array processing ─────────
    pe_raw = _extract("pe_ratio")
    earnings_growth_raw = _extract("earnings_growth_yoy")
    for i, is_oo in enumerate(one_off_flags):
        if is_oo:
            pe_raw[i] = np.nan
            earnings_growth_raw[i] = np.nan

    # ── Gate 4: Winsorise all metric arrays at configured percentiles ──────────
    lo = settings.SCORE_WINSOR_LOWER_PCT
    hi = settings.SCORE_WINSOR_UPPER_PCT

    quality_pcts: dict[str, np.ndarray] = {
        "roe":        _percentile_ranks(_winsorize(_extract("roe"), lower_pct=lo, upper_pct=hi)),
        "roce":       _percentile_ranks(_winsorize(_extract("roce"), lower_pct=lo, upper_pct=hi)),
        "net_margin": _percentile_ranks(_winsorize(_extract("net_margin"), lower_pct=lo, upper_pct=hi)),
        "roa":        _percentile_ranks(_winsorize(_extract("roa"), lower_pct=lo, upper_pct=hi)),
    }

    valuation_pcts: dict[str, np.ndarray] = {
        "pe_ratio":      _percentile_ranks(_winsorize(pe_raw, lower_pct=lo, upper_pct=hi), invert=True),
        "pb_ratio":      _percentile_ranks(_winsorize(_extract("pb_ratio"), lower_pct=lo, upper_pct=hi), invert=True),
        "ev_ebitda":     _percentile_ranks(_winsorize(_extract("ev_ebitda"), lower_pct=lo, upper_pct=hi), invert=True),
        "dividend_yield":_percentile_ranks(_winsorize(_extract("dividend_yield"), lower_pct=lo, upper_pct=hi)),
    }

    consistency_arr = _build_consistency_array(records, company_history)
    growth_pcts: dict[str, np.ndarray] = {
        "revenue_growth_yoy":         _percentile_ranks(_winsorize(_extract("revenue_growth_yoy"), lower_pct=lo, upper_pct=hi)),
        "earnings_growth_yoy":        _percentile_ranks(_winsorize(earnings_growth_raw, lower_pct=lo, upper_pct=hi)),
        "revenue_growth_consistency":  _percentile_ranks(_winsorize(consistency_arr, lower_pct=lo, upper_pct=hi), invert=True),
    }

    health_pcts: dict[str, np.ndarray] = {
        m: _percentile_ranks(_winsorize(_extract(m), lower_pct=lo, upper_pct=hi), invert=(m in _HEALTH_INVERTED))
        for m in _HEALTH_METRIC_WEIGHTS
    }

    # ── Score each company ─────────────────────────────────────────────────────
    results: list[FundamentalScore] = []

    for i, record in enumerate(records):
        cid = record.company_id
        symbol, _ = meta.get(cid, (str(cid), None))

        def _pct_val(arr: np.ndarray, _i: int = i) -> float | None:
            v = arr[_i]
            return None if np.isnan(v) else float(v)

        q_scores = {m: _pct_val(quality_pcts[m]) for m in quality_pcts}
        v_scores = {m: _pct_val(valuation_pcts[m]) for m in valuation_pcts}
        g_scores = {m: _pct_val(growth_pcts[m]) for m in growth_pcts}
        h_scores = {m: _pct_val(health_pcts[m]) for m in health_pcts}

        quality_score = _weighted_subscore(q_scores, _QUALITY_METRIC_WEIGHTS)
        valuation_score = _weighted_subscore(v_scores, _VALUATION_METRIC_WEIGHTS)
        growth_score = _weighted_subscore(g_scores, _GROWTH_METRIC_WEIGHTS)
        health_score = _weighted_subscore(h_scores, _HEALTH_METRIC_WEIGHTS)

        fundamental_score = (
            quality_score * _QUALITY_W
            + valuation_score * _VALUATION_W
            + growth_score * _GROWTH_W
            + health_score * _HEALTH_W
        )
        fundamental_score = max(0.0, min(100.0, fundamental_score))

        dq_score = _compute_data_quality_score(
            record,
            is_one_off=one_off_flags[i],
            margin_implausible=margin_implausible_flags[i],
            current_year=current_year,
        )

        pillar_coverage = build_pillar_coverage(
            {
                "quality": q_scores,
                "valuation": v_scores,
                "growth": g_scores,
                "health": h_scores,
            }
        )

        results.append(
            FundamentalScore(
                company_id=cid,
                symbol=symbol,
                fiscal_year=record.fiscal_year,
                quality_score=round(quality_score, 4),
                valuation_score=round(valuation_score, 4),
                growth_score=round(growth_score, 4),
                health_score=round(health_score, 4),
                fundamental_score=round(fundamental_score, 4),
                data_quality_score=round(dq_score, 4),
                universe_size=n,
                sector_rank=None,   # filled after all scores are known
                universe_rank=0,    # filled below
                pillar_coverage=pillar_coverage,
            )
        )

    # ── Assign universe ranks (best score = rank 1) ────────────────────────────
    scores_arr = np.array([r.fundamental_score for r in results], dtype=float)
    universe_ranks = rankdata(-scores_arr, method="average")
    for i, r in enumerate(results):
        r.universe_rank = int(round(universe_ranks[i]))

    # ── Assign sector ranks ────────────────────────────────────────────────────
    if meta:
        sector_groups: dict[int, list[int]] = {}
        for i, r in enumerate(results):
            sid = meta.get(r.company_id, (None, None))[1]
            if sid is not None:
                sector_groups.setdefault(sid, []).append(i)

        for indices in sector_groups.values():
            sector_scores = np.array([results[j].fundamental_score for j in indices])
            sector_ranks = rankdata(-sector_scores, method="average")
            for k, idx in enumerate(indices):
                results[idx].sector_rank = int(round(sector_ranks[k]))

    # ── Sort by fundamental_score descending ──────────────────────────────────
    results.sort(key=lambda r: r.fundamental_score, reverse=True)

    _log.info(
        "fundamental_nonbank.score_universe.complete",
        universe_size=n,
        top_symbol=results[0].symbol if results else None,
    )

    return results


def score_single(
    fund: AnnualFundamental,
    universe: list[AnnualFundamental],
    company_metadata: dict[int, tuple[str, int | None]] | None = None,
) -> FundamentalScore:
    """Score one company relative to the provided universe.

    If *fund* is not already present in *universe* (by company_id), it is
    appended so that percentile ranking includes it.

    Args:
        fund:             The company to score.
        universe:         Full universe of AnnualFundamental rows for context.
        company_metadata: Optional mapping company_id → (symbol, sector_id).

    Returns:
        FundamentalScore for *fund*.

    Raises:
        RuntimeError: If the company is absent from the scoring output (internal
                      invariant violation — should never occur).
    """
    all_funds = list(universe)
    existing_ids = {f.company_id for f in all_funds}
    if fund.company_id not in existing_ids:
        all_funds.append(fund)

    scored = score_universe(all_funds, company_metadata=company_metadata)

    for s in scored:
        if s.company_id == fund.company_id:
            return s

    raise RuntimeError(
        f"score_single: company_id {fund.company_id} missing from scoring output"
    )
