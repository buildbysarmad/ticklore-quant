from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class WatchlistItem(Base, TimestampMixin):
    """Single-user watchlist entry.

    Snapshots the composite score and signal at add time so the UI can show
    "delta since you added it" without replaying score history.
    """

    __tablename__ = "watchlist_items"
    __table_args__ = (
        UniqueConstraint("company_id", name="uq_watchlist_items_company"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    score_at_add: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    signal_at_add: Mapped[str | None] = mapped_column(String(30))
    note: Mapped[str | None] = mapped_column(Text)
