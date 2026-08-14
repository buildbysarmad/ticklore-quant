from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class WatchlistAddRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=12)
    note: str | None = Field(default=None, max_length=500)


class WatchlistItemResponse(BaseModel):
    """A watched company enriched with its latest score and delta since added."""

    model_config = ConfigDict(from_attributes=True)
    symbol: str
    name: str
    sector_name: str | None = None
    is_bank: bool = False
    added_at: datetime
    note: str | None = None
    score_at_add: Decimal | None = None
    signal_at_add: str | None = None
    # Latest state
    composite_score: Decimal | None = None
    signal: str | None = None
    signal_strength: str | None = None
    confidence: str | None = None
    scored_at: datetime | None = None
    latest_close: Decimal | None = None
    # Movement since the item was added
    delta_since_add: Decimal | None = None
    signal_changed: bool = False
