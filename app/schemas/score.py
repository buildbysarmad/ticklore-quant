from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict


class CompositeScoreResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    scored_at: datetime
    fiscal_year: int
    composite_score: Decimal
    signal: str
    signal_strength: str | None = None
    universe_rank: int | None = None
    sector_rank: int | None = None
    quality_score: Decimal | None = None
    valuation_score: Decimal | None = None
    growth_score: Decimal | None = None
    health_score: Decimal | None = None
    profitability_score: Decimal | None = None
    asset_quality_score: Decimal | None = None
    capital_score: Decimal | None = None
    technical_score: Decimal | None = None
    macro_adjustment: Decimal | None = None
    sbp_policy_rate: Decimal | None = None
    data_quality_score: Decimal | None = None
    pillar_coverage: dict[str, Any] | None = None
    confidence: str | None = None


class ScreenerRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    symbol: str
    name: str
    sector: str | None = None
    is_bank: bool = False
    signal: str
    signal_strength: str | None = None
    composite_score: Decimal
    quality_score: Decimal | None = None
    valuation_score: Decimal | None = None
    growth_score: Decimal | None = None
    health_score: Decimal | None = None
    profitability_score: Decimal | None = None
    asset_quality_score: Decimal | None = None
    capital_score: Decimal | None = None
    universe_rank: int | None = None
    sector_rank: int | None = None
    latest_close: Decimal | None = None
    scored_at: datetime
    data_quality_score: Decimal | None = None
    pillar_coverage: dict[str, Any] | None = None
    confidence: str | None = None


class ScoreChangeRow(BaseModel):
    """One company's movement between its two most recent scoring runs."""

    model_config = ConfigDict(from_attributes=True)
    symbol: str
    name: str
    sector: str | None = None
    is_bank: bool = False
    scored_at: datetime
    prev_scored_at: datetime | None = None
    composite_score: Decimal
    prev_score: Decimal | None = None
    delta: Decimal | None = None
    signal: str
    prev_signal: str | None = None
    signal_changed: bool = False
    confidence: str | None = None


class ChangesResponse(BaseModel):
    latest_run_at: datetime | None = None
    previous_run_at: datetime | None = None
    signal_flips: list[ScoreChangeRow]
    top_movers: list[ScoreChangeRow]


class ScoringRunSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    total_scored: int
    buy_count: int
    hold_count: int
    sell_count: int
    nocall_count: int = 0
    last_scored_at: datetime | None = None
    latest_price_date: date | None = None
    macro_sbp_rate: Decimal | None = None
    macro_cpi_yoy: Decimal | None = None
    macro_pkr_usd: Decimal | None = None


class SectorSummary(BaseModel):
    slug: str
    name: str
