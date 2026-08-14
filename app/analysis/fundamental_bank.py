"""Bank fundamental scoring: percentile-rank composite scorer for PSX bank companies.

Banks use a dedicated four-dimension scoring track because standard non-bank
metrics (D/E, current ratio) are not meaningful for financial institutions.

Dimensions and weights:
  Profitability  30%  — NIM, ROE, Cost-to-Income
  Valuation      25%  — P/B, P/E, Dividend Yield
  Asset Quality  25%  — NPL Ratio (inverted), Provision Coverage
  Capital/Funding 20% — CAR, CASA Ratio, Advances/Deposits

All sub-scores are computed as percentile ranks across the bank universe
with renormalized weights for missing metrics (same methodology as the
non-bank scorer).

data_quality_score (0–100) gates the composite signal: below
SCORE_DATA_QUALITY_MIN the composite layer emits INSUFFICIENT_RELIABLE_DATA.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import numpy as np
import structlog
from scipy.stats import rankdata

from app.analysis.fundamental_nonbank import build_pillar_coverage

_log = structlog.get_logger(__name__)

# ── Dimension weights ──────────────────────────────────────────────────────────
_PROFITABILITY_W: float = 0.30
_VALUATION_W: float = 0.25
_ASSET_QUALITY_W: float = 0.25
_CAPITAL_W: float = 0.20

# Core fields for bank data-quality completeness (must be non-NULL).
_CORE_BANK_METRICS: tuple[str, ...] = (
    "nim",
    "npl_ratio",
    "car",
    "casa_ratio",
    "pb_ratio",
    "roe",
)

# ── Profitability metric weights (from scoring.md) ─────────────────────────────
_PROFITABILITY_METRIC_WEIGHTS: dict[str, float] = {
    "nim": 0.40,            # higher = better
    "roe": 0.35,            # higher = better (from annual_fundamentals)
    "cost_to_income": 0.25, # lower = better (inverted)
}
_PROFITABILITY_INVERTED: frozenset[str] = frozenset({"cost_to_income"})

# ── Valuation metric weights ───────────────────────────────────────────────────
_VALUATION_METRIC_WEIGHTS: dict[str, float] = {
    "pb_ratio": 0.50,       # lower = better (inverted)
    "pe_ratio": 0.30,       # lower = better (inverted)
    "dividend_yield": 0.20, # higher = better (not inverted)
}
_VALUATION_INVERTED: frozenset[str] = frozenset({"pb_ratio", "pe_ratio"})

# ── Asset Quality metric weights ───────────────────────────────────────────────
_ASSET_QUALITY_METRIC_WEIGHTS: dict[str, float] = {
    "npl_ratio": 0.55,           # lower = better (inverted)
    "provision_coverage": 0.45,  # higher = better
}
_ASSET_QUALITY_INVERTED: frozenset[str] = frozenset({"npl_ratio"})

# ── Capital & Funding metric weights ──────────────────────────────────────────
_CAPITAL_METRIC_WEIGHTS: dict[str, float] = {
    "car": 0.45,                    # higher = better
    "casa_ratio": 0.35,             # higher = better
    "advances_to_deposits": 0.20,   # computed field — lower = more liquidity
}
_CAPITAL_INVERTED: frozenset[str] = frozenset()  # all higher-is-better for capital


@dataclass
class BankFundamentalScore:
    """Composite fundamental score for one bank company."""

    company_id: int
    symbol: str
    fiscal_year: int
    # Sub-scores (0–100)
    profitability_score: float
    valuation_score: float
    asset_quality_score: float
    capital_score: float
    fundamental_score: float    # weighted composite
    # Universe context
    universe_size: int
    sector_rank: int | None
    universe_rank: int
    # Below settings.SCORE_DATA_QUALITY_MIN → composite layer emits INSUFFICIENT_RELIABLE_DATA.
    data_quality_score: float
    # Per-pillar metric percentiles (None = metric missing). See FundamentalScore.
    pillar_coverage: dict[str, Any] = field(default_factory=dict)


# ── Internal helpers (mirrors fundamental_nonbank.py) ──────────────────────────

def _to_float(val: Decimal | float | int | None) -> float | None:
    """Safely convert any numeric to float; return None for null/NaN."""
    if val is None:
        return None
    try:
        f = float(val)  # type: ignore[arg-type]
        return None if np.isnan(f) else f
    except (TypeError, ValueError):
        return None


def _bank_metrics_implausible(record: Any) -> bool:
    """True when core bank ratios sit outside plausible PSX bands."""
    nim = _to_float(getattr(record, "nim", None))
    if nim is not None and (nim < 0.0 or nim > 20.0):
        return True
    npl = _to_float(getattr(record, "npl_ratio", None))
    if npl is not None and (npl < 0.0 or npl > 100.0):
        return True
    car = _to_float(getattr(record, "car", None))
    if car is not None and (car < 0.0 or car > 50.0):
        return True
    casa = _to_float(getattr(record, "casa_ratio", None))
    if casa is not None and (casa < 0.0 or casa > 100.0):
        return True
    return False


def _compute_data_quality_score(record: Any, *, current_year: int) -> float:
    """Compute a 0–100 data-quality score for one bank record.

    Three components (weights: 50 / 30 / 20):
      Completeness (0–50): fraction of _CORE_BANK_METRICS that are non-NULL.
      Plausibility (0–30): 30 if core ratios are within plausible bands.
      Recency     (0–20): decays linearly from 20 (current year) to 0 (5+ years old).
    """
    core_present = sum(
        1
        for attr in _CORE_BANK_METRICS
        if _to_float(getattr(record, attr, None)) is not None
    )
    completeness = (core_present / len(_CORE_BANK_METRICS)) * 50.0

    plausibility = 0.0 if _bank_metrics_implausible(record) else 30.0

    years_old = max(0, current_year - int(record.fiscal_year))
    recency = max(0.0, 20.0 * (1.0 - years_old / 5.0))

    return min(100.0, completeness + plausibility + recency)


def _percentile_ranks(values: np.ndarray, *, invert: bool = False) -> np.ndarray:
    """Convert float array to 0–100 percentile ranks (NaN in → NaN out).

    Single-element valid pools receive 50.0.  Tied entries share the average
    rank via scipy ``'average'`` method.

    Args:
        values: 1-D float array (may contain NaN).
        invert: If True, lowest raw value receives the highest percentile.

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

    ranks = rankdata(valid_values, method="average")
    percentiles = (ranks - 1.0) / (n_valid - 1.0) * 100.0

    if invert:
        percentiles = 100.0 - percentiles

    result[valid_mask] = percentiles
    return result


def _weighted_subscore(
    metric_percentiles: dict[str, float | None],
    weights: dict[str, float],
) -> float:
    """Weighted average with renormalized weights for available metrics.

    Companies missing metrics are not penalized; available metrics' weights
    are renormalized to sum to 1.0.  Falls back to 50.0 when all metrics missing.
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


# ── Public API ─────────────────────────────────────────────────────────────────

def score_bank_universe(
    bank_data: list[Any],
    company_metadata: dict[int, tuple[str, int | None]] | None = None,
) -> list[BankFundamentalScore]:
    """Score all bank companies in the universe via percentile-rank methodology.

    Each input object must expose the following attributes (duck-typed; works
    with ORM models or SimpleNamespace fixtures):

    From ``BankMetric`` (bank-specific data):
      nim, cost_to_income, npl_ratio, provision_coverage,
      car, casa_ratio, advances, deposits, fiscal_year, company_id

    From ``AnnualFundamental`` (shared valuation/profitability data, may be None):
      roe, pb_ratio, pe_ratio, dividend_yield

    All fields may be None/Decimal.

    Args:
        bank_data:        Combined bank metric objects for the universe (one per
                          company, latest fiscal year).
        company_metadata: Optional mapping company_id → (symbol, sector_id).

    Returns:
        List of BankFundamentalScore objects sorted by fundamental_score descending.
    """
    if not bank_data:
        _log.warning("fundamental_bank.score_bank_universe.empty_input")
        return []

    # Resolve latest record per company
    company_latest: dict[int, Any] = {}
    for record in bank_data:
        cid = record.company_id
        fy = record.fiscal_year
        if cid not in company_latest or fy > company_latest[cid].fiscal_year:
            company_latest[cid] = record

    records: list[Any] = list(company_latest.values())
    n = len(records)

    _log.info("fundamental_bank.score_bank_universe.start", universe_size=n)

    def _extract(attr: str) -> np.ndarray:
        vals: list[float] = []
        for r in records:
            f = _to_float(getattr(r, attr, None))
            vals.append(f if f is not None else np.nan)
        return np.array(vals, dtype=float)

    def _extract_computed(fn: Any) -> np.ndarray:
        vals: list[float] = []
        for r in records:
            try:
                v = fn(r)
            except Exception:
                v = None
            vals.append(v if v is not None else np.nan)
        return np.array(vals, dtype=float)

    def _advances_to_deposits(r: Any) -> float | None:
        a = _to_float(getattr(r, "advances", None))
        d = _to_float(getattr(r, "deposits", None))
        if a is None or d is None or d == 0.0:
            return None
        return a / d

    # ── Percentile rank arrays ─────────────────────────────────────────────────
    profitability_pcts: dict[str, np.ndarray] = {
        m: _percentile_ranks(_extract(m), invert=(m in _PROFITABILITY_INVERTED))
        for m in _PROFITABILITY_METRIC_WEIGHTS
    }

    valuation_pcts: dict[str, np.ndarray] = {
        m: _percentile_ranks(_extract(m), invert=(m in _VALUATION_INVERTED))
        for m in _VALUATION_METRIC_WEIGHTS
    }

    asset_quality_pcts: dict[str, np.ndarray] = {
        m: _percentile_ranks(_extract(m), invert=(m in _ASSET_QUALITY_INVERTED))
        for m in _ASSET_QUALITY_METRIC_WEIGHTS
    }

    capital_pcts: dict[str, np.ndarray] = {
        "car": _percentile_ranks(_extract("car")),
        "casa_ratio": _percentile_ranks(_extract("casa_ratio")),
        "advances_to_deposits": _percentile_ranks(
            _extract_computed(_advances_to_deposits), invert=True
        ),
    }

    # ── Score each company ─────────────────────────────────────────────────────
    results: list[BankFundamentalScore] = []
    meta = company_metadata or {}
    current_year = datetime.now(UTC).year

    for i, record in enumerate(records):
        cid = record.company_id
        symbol, _ = meta.get(cid, (str(cid), None))

        def _pct_val(arr: np.ndarray) -> float | None:
            v = arr[i]
            return None if np.isnan(v) else float(v)

        p_scores = {m: _pct_val(profitability_pcts[m]) for m in profitability_pcts}
        v_scores = {m: _pct_val(valuation_pcts[m]) for m in valuation_pcts}
        aq_scores = {m: _pct_val(asset_quality_pcts[m]) for m in asset_quality_pcts}
        c_scores = {m: _pct_val(capital_pcts[m]) for m in capital_pcts}

        profitability_score = _weighted_subscore(p_scores, _PROFITABILITY_METRIC_WEIGHTS)
        valuation_score = _weighted_subscore(v_scores, _VALUATION_METRIC_WEIGHTS)
        asset_quality_score = _weighted_subscore(aq_scores, _ASSET_QUALITY_METRIC_WEIGHTS)
        capital_score = _weighted_subscore(c_scores, _CAPITAL_METRIC_WEIGHTS)

        fundamental_score = (
            profitability_score * _PROFITABILITY_W
            + valuation_score * _VALUATION_W
            + asset_quality_score * _ASSET_QUALITY_W
            + capital_score * _CAPITAL_W
        )
        fundamental_score = max(0.0, min(100.0, fundamental_score))

        dq_score = _compute_data_quality_score(record, current_year=current_year)

        pillar_coverage = build_pillar_coverage(
            {
                "profitability": p_scores,
                "valuation": v_scores,
                "asset_quality": aq_scores,
                "capital": c_scores,
            }
        )

        results.append(
            BankFundamentalScore(
                company_id=cid,
                symbol=symbol,
                fiscal_year=record.fiscal_year,
                profitability_score=round(profitability_score, 4),
                valuation_score=round(valuation_score, 4),
                asset_quality_score=round(asset_quality_score, 4),
                capital_score=round(capital_score, 4),
                fundamental_score=round(fundamental_score, 4),
                universe_size=n,
                sector_rank=None,
                universe_rank=0,
                data_quality_score=round(dq_score, 4),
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

    results.sort(key=lambda r: r.fundamental_score, reverse=True)

    _log.info(
        "fundamental_bank.score_bank_universe.complete",
        universe_size=n,
        top_symbol=results[0].symbol if results else None,
    )

    return results


def score_bank_single(
    record: Any,
    universe: list[Any],
    company_metadata: dict[int, tuple[str, int | None]] | None = None,
) -> BankFundamentalScore:
    """Score one bank relative to the provided universe.

    If *record* is not already in *universe* (by company_id), it is appended
    so the percentile ranking includes it.

    Args:
        record:           The bank data object to score.
        universe:         Full universe of bank data objects for context.
        company_metadata: Optional mapping company_id → (symbol, sector_id).

    Returns:
        BankFundamentalScore for *record*.

    Raises:
        RuntimeError: If the company is absent from scoring output.
    """
    all_records = list(universe)
    existing_ids = {r.company_id for r in all_records}
    if record.company_id not in existing_ids:
        all_records.append(record)

    scored = score_bank_universe(all_records, company_metadata=company_metadata)

    for s in scored:
        if s.company_id == record.company_id:
            return s

    raise RuntimeError(
        f"score_bank_single: company_id {record.company_id} missing from scoring output"
    )
