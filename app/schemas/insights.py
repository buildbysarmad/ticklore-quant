from pydantic import BaseModel


class CagrMetric(BaseModel):
    label: str
    cagr_1y: float | None = None
    cagr_3y: float | None = None
    cagr_5y: float | None = None


class CagrResponse(BaseModel):
    symbol: str
    name: str
    metrics: list[CagrMetric]
    rule_of_72_1y: float | None = None
    rule_of_72_3y: float | None = None
    rule_of_72_5y: float | None = None


class CagrRankingRow(BaseModel):
    symbol: str
    name: str
    sector: str | None = None
    current_price: float | None = None
    price_cagr_1y: float | None = None
    price_cagr_3y: float | None = None
    price_cagr_5y: float | None = None
    rule_of_72: float | None = None


class ParetoItem(BaseModel):
    symbol: str
    name: str
    value: float
    cumulative_pct: float


class ParetoResponse(BaseModel):
    analysis_type: str
    items: list[ParetoItem]
    top_20_count: int


class AssetAllocationResponse(BaseModel):
    age: int
    equity_pct: float
    fixed_income_pct: float
    equity_label: str
    fixed_income_label: str
    sbp_rate: float | None = None
    sbp_explanation: str


class ValuationModel(BaseModel):
    model_name: str
    fair_price: float | None = None
    upside_pct: float | None = None
    explanation: str


class ValuationResponse(BaseModel):
    symbol: str
    name: str
    current_price: float
    models: list[ValuationModel]
    consensus_low: float | None = None
    consensus_mid: float | None = None
    consensus_high: float | None = None
    price_target_6m: float | None = None
    upside_6m_pct: float | None = None
