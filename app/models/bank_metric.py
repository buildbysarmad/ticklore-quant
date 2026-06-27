from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin

from decimal import Decimal


class BankMetric(Base, TimestampMixin):
    __tablename__ = "bank_metrics"
    __table_args__ = (
        UniqueConstraint("company_id", "fiscal_year", name="uq_bank_metrics_company_fiscal"),
        Index("idx_bank_metrics_company_id", "company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    fiscal_year: Mapped[int]

    # Profitability
    nim: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    nii: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    cost_to_income: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))

    # Asset Quality
    npl_ratio: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    provision_coverage: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))

    # Capital & Funding
    car: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    casa_ratio: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    advances: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    deposits: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))

    # Source
    source: Mapped[str] = mapped_column(String(50))
    pdf_url: Mapped[str | None] = mapped_column(Text)
    extracted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
