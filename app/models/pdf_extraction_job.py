from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class PdfExtractionJob(Base, TimestampMixin):
    __tablename__ = "pdf_extraction_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','processing','done','failed','ocr_fallback')",
            name="ck_pdf_job_status",
        ),
        UniqueConstraint("company_id", "fiscal_year", name="uq_pdf_jobs_company_fiscal"),
        Index("idx_pdf_jobs_status", "status"),
        Index("idx_pdf_jobs_company_id", "company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    fiscal_year: Mapped[int]
    pdf_url: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), server_default="pending")
    parser_used: Mapped[str | None] = mapped_column(String(30))
    error_message: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    last_attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
