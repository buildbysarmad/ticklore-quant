from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class AnnualFundamentalSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    fiscal_year: int
    total_assets: Decimal | None = None
    total_equity: Decimal | None = None
    total_liabilities: Decimal | None = None
    long_term_debt: Decimal | None = None
    short_term_debt: Decimal | None = None
    cash_equivalents: Decimal | None = None
    revenue: Decimal | None = None
    gross_profit: Decimal | None = None
    operating_profit: Decimal | None = None
    net_profit: Decimal | None = None
    eps: Decimal | None = None
    dps: Decimal | None = None
    book_value_per_share: Decimal | None = None
    pe_ratio: Decimal | None = None
    pb_ratio: Decimal | None = None
    ev_ebitda: Decimal | None = None
    dividend_yield: Decimal | None = None
    roe: Decimal | None = None
    roa: Decimal | None = None
    net_margin: Decimal | None = None
    operating_margin: Decimal | None = None
    gross_margin: Decimal | None = None
    current_ratio: Decimal | None = None
    debt_to_equity: Decimal | None = None
    interest_coverage: Decimal | None = None
    revenue_growth_yoy: Decimal | None = None
    earnings_growth_yoy: Decimal | None = None


class QuarterlyFundamentalSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    fiscal_year: int
    quarter: int
    revenue: Decimal | None = None
    net_profit: Decimal | None = None
    eps: Decimal | None = None
    gross_margin: Decimal | None = None
    operating_margin: Decimal | None = None
    net_margin: Decimal | None = None
    revenue_growth_qoq: Decimal | None = None
    earnings_growth_qoq: Decimal | None = None


class FundamentalsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    symbol: str
    annual: list[AnnualFundamentalSchema]
    quarterly: list[QuarterlyFundamentalSchema]
