from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    SmallInteger,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class QuarterlyFundamental(Base, TimestampMixin):
    __tablename__ = "quarterly_fundamentals"
    __table_args__ = (
        CheckConstraint("quarter BETWEEN 1 AND 4", name="ck_qtr_fund_quarter"),
        UniqueConstraint(
            "company_id", "fiscal_year", "quarter", name="uq_qtr_fund_company_fiscal_qtr"
        ),
        Index("idx_qtr_fund_company_id", "company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    fiscal_year: Mapped[int]
    quarter: Mapped[int] = mapped_column(SmallInteger)

    revenue: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    net_profit: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    eps: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    gross_margin: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    operating_margin: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    net_margin: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    revenue_growth_qoq: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    earnings_growth_qoq: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))

    source: Mapped[str] = mapped_column(String(50), server_default="pkfinance")
    scraped_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
