"""Turn pillar_coverage metric percentiles into plain-language score drivers.

The scorers store a goodness-oriented percentile per metric (inverted metrics
like P/E are already flipped, so a high percentile always means "good vs the
universe"). This module ranks those percentiles by weighted impact and renders
them as short human phrases for the verdict / why panels.
"""

from __future__ import annotations

from typing import Any, TypedDict

from app.analysis.fundamental_bank import (
    _ASSET_QUALITY_METRIC_WEIGHTS,
    _ASSET_QUALITY_W,
    _CAPITAL_METRIC_WEIGHTS,
    _CAPITAL_W,
    _PROFITABILITY_METRIC_WEIGHTS,
    _PROFITABILITY_W,
    _VALUATION_METRIC_WEIGHTS as _BANK_VALUATION_METRIC_WEIGHTS,
    _VALUATION_W as _BANK_VALUATION_W,
)
from app.analysis.fundamental_nonbank import (
    _GROWTH_METRIC_WEIGHTS,
    _GROWTH_W,
    _HEALTH_METRIC_WEIGHTS,
    _HEALTH_W,
    _QUALITY_METRIC_WEIGHTS,
    _QUALITY_W,
    _VALUATION_METRIC_WEIGHTS,
    _VALUATION_W,
)

PILLAR_LABELS: dict[str, str] = {
    "quality": "Quality",
    "valuation": "Valuation",
    "growth": "Growth",
    "health": "Health",
    "profitability": "Profitability",
    "asset_quality": "Asset quality",
    "capital": "Capital & funding",
}

# metric key → (label, phrase when strong, phrase when weak)
METRIC_INFO: dict[str, tuple[str, str, str]] = {
    "roe": ("ROE", "strong return on equity", "weak return on equity"),
    "roce": ("ROCE", "efficient capital use", "poor capital efficiency"),
    "net_margin": ("Net margin", "keeps a fat slice of every rupee sold", "thin profit margins"),
    "roa": ("ROA", "assets work hard for profit", "assets generate little profit"),
    "pe_ratio": ("P/E", "cheap on earnings", "expensive on earnings"),
    "pb_ratio": ("P/B", "cheap on book value", "expensive on book value"),
    "ev_ebitda": ("EV/EBITDA", "cheap on cash flow", "expensive on cash flow"),
    "dividend_yield": ("Dividend yield", "pays a generous dividend", "pays little or no dividend"),
    "revenue_growth_yoy": ("Revenue growth", "sales growing fast", "sales shrinking or stalling"),
    "earnings_growth_yoy": ("Earnings growth", "profits growing fast", "profits shrinking"),
    "revenue_growth_consistency": ("Growth consistency", "steady, repeatable growth", "erratic growth"),
    "current_ratio": ("Current ratio", "comfortable short-term liquidity", "tight short-term liquidity"),
    "debt_to_equity": ("Debt/equity", "light debt load", "heavy debt load"),
    "interest_coverage": ("Interest coverage", "easily services its debt", "struggles to cover interest"),
    "nim": ("Net interest margin", "wide lending spread", "thin lending spread"),
    "cost_to_income": ("Cost-to-income", "runs lean", "high cost base"),
    "npl_ratio": ("NPL ratio", "clean loan book", "loan book stressed by bad loans"),
    "provision_coverage": ("Provision coverage", "well provisioned against bad loans", "under-provisioned"),
    "car": ("Capital adequacy", "strong capital buffer", "thin capital buffer"),
    "casa_ratio": ("CASA ratio", "cheap deposit funding", "costly deposit funding"),
    "advances_to_deposits": ("Advances/deposits", "liquid balance sheet", "stretched lending book"),
}

# pillar → (pillar weight, metric weight map) — reuses the scoring constants so
# driver ranking stays in sync with the actual model.
_PILLAR_WEIGHTS: dict[str, tuple[float, dict[str, float]]] = {
    "quality": (_QUALITY_W, _QUALITY_METRIC_WEIGHTS),
    "valuation": (_VALUATION_W, _VALUATION_METRIC_WEIGHTS),
    "growth": (_GROWTH_W, _GROWTH_METRIC_WEIGHTS),
    "health": (_HEALTH_W, _HEALTH_METRIC_WEIGHTS),
    "profitability": (_PROFITABILITY_W, _PROFITABILITY_METRIC_WEIGHTS),
    "asset_quality": (_ASSET_QUALITY_W, _ASSET_QUALITY_METRIC_WEIGHTS),
    "capital": (_CAPITAL_W, _CAPITAL_METRIC_WEIGHTS),
}
# Bank valuation uses different metric weights than non-bank valuation; resolve
# by metric presence at runtime (pe/pb/dividend_yield exist in both maps).
_BANK_VALUATION = (_BANK_VALUATION_W, _BANK_VALUATION_METRIC_WEIGHTS)


class Driver(TypedDict):
    metric: str
    label: str
    phrase: str
    percentile: float
    pillar: str
    pillar_label: str


class MissingMetric(TypedDict):
    metric: str
    label: str
    pillar: str
    pillar_label: str


def _metric_weight(pillar: str, metric: str, is_bank: bool) -> float:
    if pillar == "valuation" and is_bank:
        pillar_w, metric_weights = _BANK_VALUATION
    else:
        pillar_w, metric_weights = _PILLAR_WEIGHTS.get(pillar, (0.0, {}))
    return pillar_w * metric_weights.get(metric, 0.0)


def extract_drivers(
    pillar_coverage: dict[str, Any] | None,
    *,
    is_bank: bool = False,
    limit: int = 3,
) -> dict[str, Any]:
    """Rank metric percentiles into top positive / negative drivers + missing list.

    Returns {"positive": [Driver], "negative": [Driver], "missing": [MissingMetric]}.
    A metric counts as a positive driver at percentile ≥ 60 and negative at ≤ 40;
    ordering is by |percentile − 50| × model weight so heavyweight metrics rank
    above trivia.
    """
    positive: list[tuple[float, Driver]] = []
    negative: list[tuple[float, Driver]] = []
    missing: list[MissingMetric] = []

    if not pillar_coverage:
        return {"positive": [], "negative": [], "missing": []}

    for pillar, payload in pillar_coverage.items():
        metrics: dict[str, Any] = (
            payload.get("metrics", {}) if isinstance(payload, dict) else {}
        )
        pillar_label = PILLAR_LABELS.get(pillar, pillar.title())
        for metric, pct_value in metrics.items():
            label, good, bad = METRIC_INFO.get(metric, (metric, "strong", "weak"))
            if pct_value is None:
                missing.append(
                    MissingMetric(
                        metric=metric,
                        label=label,
                        pillar=pillar,
                        pillar_label=pillar_label,
                    )
                )
                continue
            p = float(pct_value)
            impact = abs(p - 50.0) * _metric_weight(pillar, metric, is_bank)
            driver = Driver(
                metric=metric,
                label=label,
                phrase=good if p >= 50.0 else bad,
                percentile=round(p),
                pillar=pillar,
                pillar_label=pillar_label,
            )
            if p >= 60.0:
                positive.append((impact, driver))
            elif p <= 40.0:
                negative.append((impact, driver))

    positive.sort(key=lambda t: t[0], reverse=True)
    negative.sort(key=lambda t: t[0], reverse=True)

    return {
        "positive": [d for _, d in positive[:limit]],
        "negative": [d for _, d in negative[:limit]],
        "missing": missing,
    }


def coverage_stats(pillar_coverage: dict[str, Any] | None) -> dict[str, Any]:
    """Per-pillar and overall present/total metric counts for the coverage UI."""
    pillars: dict[str, dict[str, Any]] = {}
    present_total = 0
    expected_total = 0
    if pillar_coverage:
        for pillar, payload in pillar_coverage.items():
            metrics: dict[str, Any] = (
                payload.get("metrics", {}) if isinstance(payload, dict) else {}
            )
            present = sum(1 for v in metrics.values() if v is not None)
            total = len(metrics)
            present_total += present
            expected_total += total
            pillars[pillar] = {
                "label": PILLAR_LABELS.get(pillar, pillar.title()),
                "present": present,
                "total": total,
                "metrics": {
                    m: {
                        "label": METRIC_INFO.get(m, (m, "", ""))[0],
                        "percentile": (round(float(v)) if v is not None else None),
                    }
                    for m, v in metrics.items()
                },
            }
    return {
        "pillars": pillars,
        "present": present_total,
        "total": expected_total,
        "fraction": (present_total / expected_total) if expected_total else 0.0,
    }
