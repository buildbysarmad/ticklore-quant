from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class PricePoint(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    date: date
    open: Decimal | None = None
    high: Decimal | None = None
    low: Decimal | None = None
    close: Decimal
    volume: int | None = None


class PriceHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    symbol: str
    prices: list[PricePoint]
