from datetime import datetime
from decimal import Decimal

from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class CompositeScore(Base, TimestampMixin):
    __tablename__ = "composite_scores"
    __table_args__ = (
        CheckConstraint(
            "signal IN ('BUY','HOLD','SELL','INSUFFICIENT_RELIABLE_DATA')",
            name="ck_composite_signal",
        ),
        CheckConstraint(
            "signal_strength IN ('STRONG','MODERATE','WEAK')",
            name="ck_composite_signal_strength",
        ),
        UniqueConstraint(
            "company_id", "scored_at", name="uq_composite_scores_company_scored_at"
        ),
        Index("idx_composite_scores_company_id", "company_id"),
        Index("idx_composite_scores_signal", "signal"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    scored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    fiscal_year: Mapped[int]

    # Non-bank sub-scores
    quality_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    valuation_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    growth_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    health_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))

    # Bank-specific sub-scores (NULL for non-banks)
    profitability_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    asset_quality_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    capital_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))

    # Shared
    technical_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    macro_adjustment: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    composite_score: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    # signal is String(30) to accommodate "INSUFFICIENT_RELIABLE_DATA"
    signal: Mapped[str] = mapped_column(String(30))
    signal_strength: Mapped[str | None] = mapped_column(String(10))
    # data_quality_score (0-100): ratio completeness + plausibility + recency.
    # NULL for bank companies (bank scorer does not compute it yet).
    data_quality_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    # Per-pillar metric percentiles: {"quality": {"metrics": {"roe": 82.5, ...}}, ...}
    # None percentile = metric missing from source data. Powers coverage/driver UI.
    pillar_coverage: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Confidence tier: HIGH | MEDIUM | LOW | INSUFFICIENT
    confidence: Mapped[str | None] = mapped_column(String(12))

    # Universe and sector ranking
    universe_rank: Mapped[int | None] = mapped_column(Integer)
    sector_rank: Mapped[int | None] = mapped_column(Integer)

    # Macro snapshot at score time
    sbp_policy_rate: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
