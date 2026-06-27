from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class AnnualFundamental(Base, TimestampMixin):
    __tablename__ = "annual_fundamentals"
    __table_args__ = (
        UniqueConstraint("company_id", "fiscal_year", name="uq_annual_fund_company_fiscal"),
        Index("idx_annual_fund_company_id", "company_id"),
        Index("idx_annual_fund_fiscal_year", "fiscal_year"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    fiscal_year: Mapped[int]

    # Balance Sheet
    total_assets: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    total_equity: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    total_liabilities: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    long_term_debt: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    short_term_debt: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    cash_equivalents: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    retained_earnings: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))

    # Income Statement
    revenue: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    gross_profit: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    operating_profit: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    net_profit: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    interest_expense: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    tax_expense: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))

    # Per Share
    eps: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    dps: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    book_value_per_share: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    shares_outstanding: Mapped[int | None] = mapped_column(BigInteger)

    # Valuation
    pe_ratio: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    pb_ratio: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    ev_ebitda: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    dividend_yield: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))

    # Profitability
    roe: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    roce: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    roa: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    net_margin: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    operating_margin: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    gross_margin: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))

    # Health
    current_ratio: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    debt_to_equity: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    interest_coverage: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))

    # Growth
    revenue_growth_yoy: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    earnings_growth_yoy: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))

    # Meta
    source: Mapped[str] = mapped_column(String(50), server_default="pkfinance")
    scraped_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
