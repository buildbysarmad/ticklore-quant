from datetime import date, datetime
from decimal import Decimal
from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict

T = TypeVar("T")


class PaginatedResponse(BaseModel, Generic[T]):
    model_config = ConfigDict(from_attributes=True)
    total: int
    limit: int
    offset: int
    items: list[T]


class CompanyListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    symbol: str
    name: str
    sector_name: str | None = None
    is_bank: bool
    is_active: bool


class CompanySearchItem(BaseModel):
    """Lightweight typeahead result for the global symbol search."""

    model_config = ConfigDict(from_attributes=True)
    symbol: str
    name: str
    sector_name: str | None = None
    is_bank: bool
    signal: str | None = None
    composite_score: Decimal | None = None


class CompositeScoreSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    composite_score: Decimal
    signal: str
    signal_strength: str | None = None
    universe_rank: int | None = None
    sector_rank: int | None = None
    scored_at: datetime


class CompanyDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    symbol: str
    name: str
    sector_name: str | None = None
    is_bank: bool
    is_active: bool
    listing_status: str = "NORMAL"
    listed_on: date | None = None
    shares_outstanding: int | None = None
    latest_score: CompositeScoreSummary | None = None
    latest_close: Decimal | None = None
