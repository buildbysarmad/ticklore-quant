"""Insights analysis: pure computation functions for layman-friendly metrics.

All functions are stateless and DB-free. They receive data and return results.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from statistics import mean


# ── Layman translations ──────────────────────────────────────────────────────

LAYMAN_TRANSLATIONS: dict[str, dict[str, str]] = {
    "pe_ratio": {
        "name": "P/E Ratio",
        "explanation": "How many years of profits you're paying for",
    },
    "pb_ratio": {
        "name": "P/B Ratio",
        "explanation": "Price vs what the company actually owns",
    },
    "roe": {
        "name": "ROE",
        "explanation": "How well the company uses your money to make more money",
    },
    "roa": {
        "name": "ROA",
        "explanation": "How efficiently the company uses all its assets to generate profit",
    },
    "dividend_yield": {
        "name": "Dividend Yield",
        "explanation": "Cash you get back each year just for holding the stock",
    },
    "cagr": {
        "name": "CAGR",
        "explanation": "Average yearly growth rate if growth was smooth",
    },
    "sbp_policy_rate": {
        "name": "SBP Policy Rate",
        "explanation": "Pakistan's base interest rate \u2014 what banks pay to borrow from SBP",
    },
    "cpi": {
        "name": "CPI / Inflation",
        "explanation": "How fast prices are rising (inflation)",
    },
    "rule_of_72": {
        "name": "Rule of 72",
        "explanation": "Quick way to estimate how many years to double your money",
    },
    "eps": {
        "name": "EPS",
        "explanation": "Profit the company made per share you own",
    },
    "dps": {
        "name": "DPS",
        "explanation": "Cash dividend paid per share you own",
    },
    "book_value": {
        "name": "Book Value",
        "explanation": "What the company's assets minus debts is worth, per share",
    },
    "ev_ebitda": {
        "name": "EV/EBITDA",
        "explanation": "Company's total value relative to its operating cash flow",
    },
    "current_ratio": {
        "name": "Current Ratio",
        "explanation": "Can the company pay its bills in the next 12 months?",
    },
    "debt_to_equity": {
        "name": "Debt/Equity",
        "explanation": "How much the company owes vs what it owns",
    },
    "net_margin": {
        "name": "Net Margin",
        "explanation": "How much of each rupee of revenue the company keeps as profit",
    },
    "revenue_growth_yoy": {
        "name": "Revenue Growth (YoY)",
        "explanation": "How much the company's sales grew compared to last year",
    },
    "pkr_usd": {
        "name": "PKR/USD",
        "explanation": "How many Pakistani Rupees you need to buy one US Dollar",
    },
}


# ── CAGR ─────────────────────────────────────────────────────────────────────


def compute_cagr(
    start_value: float | Decimal, end_value: float | Decimal, years: int
) -> float | None:
    """CAGR = (End/Start)^(1/n) - 1. Returns None if inputs are invalid."""
    start = float(start_value)
    end = float(end_value)
    if start <= 0 or end <= 0 or years <= 0:
        return None
    return (end / start) ** (1.0 / years) - 1.0


def compute_rule_of_72(cagr_pct: float) -> float | None:
    """Years to double = 72 / CAGR%. Returns None if CAGR is not positive."""
    if cagr_pct <= 0:
        return None
    return 72.0 / cagr_pct


def compute_cagr_table(
    annual_fundamentals: list[dict],
    price_history: dict[str, float | None],
) -> dict:
    """Compute CAGR metrics for a single company.

    Args:
        annual_fundamentals: sorted by fiscal_year ascending, each dict has
            fiscal_year, revenue, net_profit, eps.
        price_history: keys are current_close, close_1y, close_3y, close_5y.

    Returns dict with metrics list and rule_of_72 values.
    """
    metrics: list[dict] = []

    for label, field in [
        ("Revenue", "revenue"),
        ("Net Profit", "net_profit"),
        ("EPS", "eps"),
    ]:
        cagrs: dict[str, float | None] = {}
        if len(annual_fundamentals) >= 2:
            start = annual_fundamentals[0].get(field)
            end = annual_fundamentals[-1].get(field)
            n = len(annual_fundamentals) - 1
            if start and end:
                for window, suffix in [(1, "1y"), (3, "3y"), (5, "5y")]:
                    if n >= window:
                        s = annual_fundamentals[-1 - window].get(field)
                        e = annual_fundamentals[-1].get(field)
                        if s and e:
                            cagrs[suffix] = compute_cagr(s, e, window)
        metrics.append(
            {
                "label": label,
                "cagr_1y": cagrs.get("1y"),
                "cagr_3y": cagrs.get("3y"),
                "cagr_5y": cagrs.get("5y"),
            }
        )

    # Price CAGR
    price_cagrs: dict[str, float | None] = {}
    current = price_history.get("current_close")
    if current:
        for window, key in [(1, "close_1y"), (3, "close_3y"), (5, "close_5y")]:
            past = price_history.get(key)
            if past:
                price_cagrs[f"{window}y"] = compute_cagr(past, current, window)

    metrics.append(
        {
            "label": "Stock Price",
            "cagr_1y": price_cagrs.get("1y"),
            "cagr_3y": price_cagrs.get("3y"),
            "cagr_5y": price_cagrs.get("5y"),
        }
    )

    # Rule of 72 based on price CAGR (convert from decimal to %)
    r72: dict[str, float | None] = {}
    for suffix in ("1y", "3y", "5y"):
        c = price_cagrs.get(suffix)
        if c is not None:
            r72[suffix] = compute_rule_of_72(c * 100)

    return {
        "metrics": metrics,
        "rule_of_72_1y": r72.get("1y"),
        "rule_of_72_3y": r72.get("3y"),
        "rule_of_72_5y": r72.get("5y"),
    }


# ── Pareto ───────────────────────────────────────────────────────────────────


def compute_pareto_returns(
    companies: list[dict],
) -> dict:
    """Pareto analysis on stock returns.

    Args:
        companies: each dict has symbol, name, return_pct.

    Returns dict with sorted items (cumulative_pct added), top_20_count.
    """
    positive = [c for c in companies if c.get("return_pct", 0) > 0]
    positive.sort(key=lambda c: c["return_pct"], reverse=True)

    total_return = sum(c["return_pct"] for c in positive) if positive else 1
    cumulative = 0.0
    items = []
    top_20_count = max(1, len(companies) // 5)

    for c in positive:
        cumulative += c["return_pct"]
        items.append(
            {
                "symbol": c["symbol"],
                "name": c["name"],
                "value": round(c["return_pct"], 2),
                "cumulative_pct": round((cumulative / total_return) * 100, 2),
            }
        )

    return {
        "analysis_type": "returns",
        "items": items,
        "top_20_count": top_20_count,
    }


def compute_pareto_volume(
    companies: list[dict],
) -> dict:
    """Pareto analysis on trading volume.

    Args:
        companies: each dict has symbol, name, total_volume.

    Returns dict with sorted items (cumulative_pct added), top_20_count.
    """
    sorted_cos = sorted(companies, key=lambda c: c.get("total_volume", 0), reverse=True)
    total_vol = sum(c.get("total_volume", 0) for c in sorted_cos) or 1
    cumulative = 0.0
    items = []
    top_20_count = max(1, len(companies) // 5)

    for c in sorted_cos:
        vol = c.get("total_volume", 0)
        cumulative += vol
        items.append(
            {
                "symbol": c["symbol"],
                "name": c["name"],
                "value": vol,
                "cumulative_pct": round((cumulative / total_vol) * 100, 2),
            }
        )

    return {
        "analysis_type": "volume",
        "items": items,
        "top_20_count": top_20_count,
    }


# ── Asset Allocation (110-Age) ───────────────────────────────────────────────


def compute_asset_allocation(age: int, sbp_rate: float | None = None) -> dict:
    """110-age rule contextualized for PSX.

    Returns equity/fixed-income split with Pakistani market labels.
    """
    equity_pct = max(0.0, min(100.0, 110.0 - age))
    fixed_income_pct = 100.0 - equity_pct

    sbp_explanation = ""
    if sbp_rate is not None:
        sbp_explanation = (
            f"Right now, bank deposits and Pakistan Savings Certificates "
            f"are offering around {sbp_rate:.1f}% per year. "
        )
        if sbp_rate >= 15:
            sbp_explanation += (
                "With rates this high, fixed-income instruments are quite attractive "
                "for the conservative portion of your portfolio."
            )
        elif sbp_rate >= 10:
            sbp_explanation += (
                "Rates are moderate \u2014 a balanced mix of equities and "
                "fixed income makes sense."
            )
        else:
            sbp_explanation += (
                "With rates this low, equities may offer better long-term returns "
                "than fixed-income instruments."
            )

    return {
        "age": age,
        "equity_pct": equity_pct,
        "fixed_income_pct": fixed_income_pct,
        "equity_label": "KSE-100 Stocks",
        "fixed_income_label": "Savings Certificates / Sukuks / Bank Deposits",
        "sbp_rate": sbp_rate,
        "sbp_explanation": sbp_explanation,
    }


# ── Valuation Models ────────────────────────────────────────────────────────


def compute_pe_fair_value(
    current_eps: float | Decimal, sector_avg_pe: float | Decimal
) -> float | None:
    """Fair Price = EPS x Sector Average PE."""
    eps = float(current_eps)
    pe = float(sector_avg_pe)
    if eps <= 0 or pe <= 0:
        return None
    return round(eps * pe, 2)


def compute_pb_fair_value(
    book_value_per_share: float | Decimal, sector_avg_pb: float | Decimal
) -> float | None:
    """Fair Price = Book Value Per Share x Sector Average PB."""
    bvps = float(book_value_per_share)
    pb = float(sector_avg_pb)
    if bvps <= 0 or pb <= 0:
        return None
    return round(bvps * pb, 2)


def compute_gordon_growth(
    dps: float | Decimal,
    earnings_growth_cagr: float,
    sbp_rate: float,
    equity_premium: float = 5.0,
) -> float | None:
    """Gordon Growth Model: P = DPS*(1+g) / (r-g).

    Args:
        dps: Current dividend per share.
        earnings_growth_cagr: Growth rate as decimal (e.g. 0.10 for 10%).
        sbp_rate: SBP policy rate as percentage (e.g. 13.0).
        equity_premium: Equity risk premium percentage (default 5%).

    Returns fair price or None if model is invalid (r <= g or dps <= 0).
    """
    d = float(dps)
    g = earnings_growth_cagr
    r = (sbp_rate + equity_premium) / 100.0

    if d <= 0 or r <= g or g < 0:
        return None
    return round(d * (1 + g) / (r - g), 2)


def compute_eps_growth_projection(
    current_eps: float | Decimal,
    eps_cagr: float,
    target_date: date,
    avg_pe: float | Decimal,
) -> float | None:
    """Project EPS forward to target_date and multiply by average PE.

    Args:
        current_eps: Latest EPS.
        eps_cagr: EPS growth rate as decimal (e.g. 0.10 for 10%).
        target_date: Target date for projection (e.g. Dec 31, 2026).
        avg_pe: Historical average PE ratio for the company.
    """
    eps = float(current_eps)
    pe = float(avg_pe)
    if eps <= 0 or pe <= 0 or eps_cagr <= 0:
        return None

    periods = (target_date - date.today()).days / 365.0
    if periods <= 0:
        return None

    projected_eps = eps * (1 + eps_cagr) ** periods
    return round(projected_eps * pe, 2)


def compute_valuation_consensus(
    pe_fair: float | None,
    pb_fair: float | None,
    gordon_fair: float | None,
    eps_proj_fair: float | None,
    current_price: float,
) -> dict:
    """Combine all valuation models into a consensus range.

    Returns dict with low/mid/high estimates, list of models with upside %.
    """
    models = []
    valid_prices: list[float] = []

    for name, fair, explanation in [
        (
            "PE-Based Fair Value",
            pe_fair,
            "If this company earned what it earns now, and the market "
            "valued it like its peers, this is what the stock would be worth",
        ),
        (
            "PB-Based Fair Value",
            pb_fair,
            "Based on what the company owns minus its debts, "
            "this is the estimated stock price",
        ),
        (
            "Gordon Growth (Dividend)",
            gordon_fair,
            "If you only cared about dividends, this is what the stock "
            "is worth based on expected future dividends",
        ),
        (
            "EPS Growth Projection",
            eps_proj_fair,
            "If earnings keep growing at their recent pace, "
            "this is the expected price by end of 2026",
        ),
    ]:
        upside = None
        if fair is not None and current_price > 0:
            upside = round(((fair - current_price) / current_price) * 100, 2)
            valid_prices.append(fair)
        models.append(
            {
                "model_name": name,
                "fair_price": fair,
                "upside_pct": upside,
                "explanation": explanation,
            }
        )

    # Filter extreme outliers (> 5x or < 0.1x current price) from consensus
    if current_price > 0:
        sane_prices = [p for p in valid_prices if 0.1 * current_price <= p <= 5 * current_price]
    else:
        sane_prices = valid_prices
    consensus_low = round(min(sane_prices), 2) if sane_prices else None
    consensus_mid = round(mean(sane_prices), 2) if sane_prices else None
    consensus_high = round(max(sane_prices), 2) if sane_prices else None

    return {
        "models": models,
        "consensus_low": consensus_low,
        "consensus_mid": consensus_mid,
        "consensus_high": consensus_high,
    }
