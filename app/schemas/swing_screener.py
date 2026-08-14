from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.analysis.swing_screener import SwingLens, SwingRejectionReason


class SwingSignal(BaseModel):
    symbol: str
    atr_pct: float
    avg_traded_value: float
    avg_volume: float
    lenses: list[SwingLens]
    rejection_reason: SwingRejectionReason | None = None

    model_config = ConfigDict(from_attributes=True)


class SwingScreenerResponse(BaseModel):
    generated_at: datetime
    candidates: list[SwingSignal]
    total_universe: int
    total_passed_liquidity_gate: int
    total_passed_volatility_gate: int
    benchmark_available: bool
