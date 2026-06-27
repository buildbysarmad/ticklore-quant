from datetime import date
from decimal import Decimal

from sqlalchemy import Date, Numeric, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class MacroSnapshot(Base, TimestampMixin):
    __tablename__ = "macro_snapshots"
    __table_args__ = (UniqueConstraint("snapshot_date", name="uq_macro_snapshots_snapshot_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_date: Mapped[date] = mapped_column(Date)
    sbp_policy_rate: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    cpi_yoy: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    cpi_mom: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    pkr_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
