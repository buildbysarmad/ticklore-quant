from datetime import date
from typing import Any

from sqlalchemy import BigInteger, Boolean, Date, ForeignKey, Index, String, and_
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import ColumnElement

from app.models.base import Base, TimestampMixin
from app.core.constants import SHELL_SYMBOL_DENYLIST

# Valid listing_status values — stored as plain strings to avoid enum migration churn.
# NORMAL: actively traded; SUSPENDED: temporarily halted; DEFAULTER: defaulter segment;
# DELISTED: removed from exchange.  Only NORMAL companies enter scoring and the UI.
LISTING_STATUS_NORMAL = "NORMAL"
LISTING_STATUS_SUSPENDED = "SUSPENDED"
LISTING_STATUS_DEFAULTER = "DEFAULTER"
LISTING_STATUS_DELISTED = "DELISTED"


class Company(Base, TimestampMixin):
    __tablename__ = "companies"
    __table_args__ = (
        Index("idx_companies_sector_id", "sector_id"),
        Index("idx_companies_is_bank", "is_bank"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    sector_id: Mapped[int | None] = mapped_column(ForeignKey("sectors.id"))
    is_bank: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # listing_status distinguishes actively-traded from suspended/defaulter/delisted.
    # Synced from PSX on every company sync run; only NORMAL companies are scored.
    listing_status: Mapped[str] = mapped_column(String(20), server_default=LISTING_STATUS_NORMAL)
    listing_status_as_of: Mapped[date | None] = mapped_column(Date)
    listed_on: Mapped[date | None] = mapped_column(Date)
    shares_outstanding: Mapped[int | None] = mapped_column(BigInteger)


def actively_listed() -> ColumnElement[bool]:
    """SQLAlchemy clause: company is active and normally listed on PSX.

    Use this on every discovery surface (screener, Today, search, insights).
    Suspended / defaulter / delisted names must not appear as investable ideas.
    """
    return and_(
        Company.is_active.is_(True),
        Company.listing_status == LISTING_STATUS_NORMAL,
        Company.symbol.notin_(sorted(SHELL_SYMBOL_DENYLIST)),
    )


def is_company_actively_listed(company: Any) -> bool:
    """Python-side check mirroring :func:`actively_listed`."""
    return bool(
        getattr(company, "is_active", False)
        and getattr(company, "listing_status", None) == LISTING_STATUS_NORMAL
        and getattr(company, "symbol", None) not in SHELL_SYMBOL_DENYLIST
    )
