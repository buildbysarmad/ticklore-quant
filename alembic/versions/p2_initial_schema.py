"""p2_initial_schema

Revision ID: a1b2c3d4e5f6
Revises:
Create Date: 2026-06-27

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1b2c3d4e5f6"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sectors",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name="uq_sectors_name"),
        sa.UniqueConstraint("slug", name="uq_sectors_slug"),
    )

    op.create_table(
        "macro_snapshots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("sbp_policy_rate", sa.Numeric(precision=6, scale=4), nullable=True),
        sa.Column("cpi_yoy", sa.Numeric(precision=6, scale=4), nullable=True),
        sa.Column("cpi_mom", sa.Numeric(precision=6, scale=4), nullable=True),
        sa.Column("pkr_usd", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("snapshot_date", name="uq_macro_snapshots_snapshot_date"),
    )

    op.create_table(
        "companies",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("symbol", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("sector_id", sa.Integer(), nullable=True),
        sa.Column("is_bank", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("listed_on", sa.Date(), nullable=True),
        sa.Column("shares_outstanding", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["sector_id"], ["sectors.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("symbol", name="uq_companies_symbol"),
    )
    op.create_index("idx_companies_sector_id", "companies", ["sector_id"])
    op.create_index("idx_companies_is_bank", "companies", ["is_bank"])

    op.create_table(
        "annual_fundamentals",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("fiscal_year", sa.Integer(), nullable=False),
        sa.Column("total_assets", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("total_equity", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("total_liabilities", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("long_term_debt", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("short_term_debt", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("cash_equivalents", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("retained_earnings", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("revenue", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("gross_profit", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("operating_profit", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("net_profit", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("interest_expense", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("tax_expense", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("eps", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("dps", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("book_value_per_share", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("shares_outstanding", sa.BigInteger(), nullable=True),
        sa.Column("pe_ratio", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("pb_ratio", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("ev_ebitda", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("dividend_yield", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("roe", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("roce", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("roa", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("net_margin", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("operating_margin", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("gross_margin", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("current_ratio", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("debt_to_equity", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("interest_coverage", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("revenue_growth_yoy", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("earnings_growth_yoy", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column(
            "source", sa.String(length=50), server_default="pkfinance", nullable=False
        ),
        sa.Column("scraped_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "company_id", "fiscal_year", name="uq_annual_fund_company_fiscal"
        ),
    )
    op.create_index("idx_annual_fund_company_id", "annual_fundamentals", ["company_id"])
    op.create_index("idx_annual_fund_fiscal_year", "annual_fundamentals", ["fiscal_year"])

    op.create_table(
        "quarterly_fundamentals",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("fiscal_year", sa.Integer(), nullable=False),
        sa.Column("quarter", sa.SmallInteger(), nullable=False),
        sa.Column("revenue", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("net_profit", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("eps", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("gross_margin", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("operating_margin", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("net_margin", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("revenue_growth_qoq", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("earnings_growth_qoq", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column(
            "source", sa.String(length=50), server_default="pkfinance", nullable=False
        ),
        sa.Column("scraped_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("quarter BETWEEN 1 AND 4", name="ck_qtr_fund_quarter"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "company_id",
            "fiscal_year",
            "quarter",
            name="uq_qtr_fund_company_fiscal_qtr",
        ),
    )
    op.create_index("idx_qtr_fund_company_id", "quarterly_fundamentals", ["company_id"])

    op.create_table(
        "bank_metrics",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("fiscal_year", sa.Integer(), nullable=False),
        sa.Column("nim", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("nii", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("cost_to_income", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("npl_ratio", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("provision_coverage", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("car", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("casa_ratio", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("advances", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("deposits", sa.Numeric(precision=20, scale=4), nullable=True),
        sa.Column("source", sa.String(length=50), nullable=False),
        sa.Column("pdf_url", sa.Text(), nullable=True),
        sa.Column("extracted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "company_id", "fiscal_year", name="uq_bank_metrics_company_fiscal"
        ),
    )
    op.create_index("idx_bank_metrics_company_id", "bank_metrics", ["company_id"])

    op.create_table(
        "daily_prices",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("open", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("high", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("low", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("close", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("volume", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", "date", name="uq_daily_prices_company_date"),
    )
    op.create_index("idx_daily_prices_company_id", "daily_prices", ["company_id"])
    op.create_index("idx_daily_prices_date", "daily_prices", ["date"])

    op.create_table(
        "composite_scores",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("scored_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fiscal_year", sa.Integer(), nullable=False),
        sa.Column("quality_score", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("valuation_score", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("growth_score", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("health_score", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("profitability_score", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("asset_quality_score", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("capital_score", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("technical_score", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("macro_adjustment", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("composite_score", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("signal", sa.String(length=10), nullable=False),
        sa.Column("signal_strength", sa.String(length=10), nullable=True),
        sa.Column("sbp_policy_rate", sa.Numeric(precision=6, scale=4), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("signal IN ('BUY','HOLD','SELL')", name="ck_composite_signal"),
        sa.CheckConstraint(
            "signal_strength IN ('STRONG','MODERATE','WEAK')",
            name="ck_composite_signal_strength",
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "company_id", "scored_at", name="uq_composite_scores_company_scored_at"
        ),
    )
    op.create_index("idx_composite_scores_company_id", "composite_scores", ["company_id"])
    op.create_index("idx_composite_scores_signal", "composite_scores", ["signal"])

    op.create_table(
        "pdf_extraction_jobs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("fiscal_year", sa.Integer(), nullable=False),
        sa.Column("pdf_url", sa.Text(), nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default="pending", nullable=False
        ),
        sa.Column("parser_used", sa.String(length=30), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("attempts", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("last_attempted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending','processing','done','failed','ocr_fallback')",
            name="ck_pdf_job_status",
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("company_id", "fiscal_year", name="uq_pdf_jobs_company_fiscal"),
    )
    op.create_index("idx_pdf_jobs_status", "pdf_extraction_jobs", ["status"])
    op.create_index("idx_pdf_jobs_company_id", "pdf_extraction_jobs", ["company_id"])


def downgrade() -> None:
    op.drop_index("idx_pdf_jobs_company_id", table_name="pdf_extraction_jobs")
    op.drop_index("idx_pdf_jobs_status", table_name="pdf_extraction_jobs")
    op.drop_table("pdf_extraction_jobs")

    op.drop_index("idx_composite_scores_signal", table_name="composite_scores")
    op.drop_index("idx_composite_scores_company_id", table_name="composite_scores")
    op.drop_table("composite_scores")

    op.drop_index("idx_daily_prices_date", table_name="daily_prices")
    op.drop_index("idx_daily_prices_company_id", table_name="daily_prices")
    op.drop_table("daily_prices")

    op.drop_index("idx_bank_metrics_company_id", table_name="bank_metrics")
    op.drop_table("bank_metrics")

    op.drop_index("idx_qtr_fund_company_id", table_name="quarterly_fundamentals")
    op.drop_table("quarterly_fundamentals")

    op.drop_index("idx_annual_fund_fiscal_year", table_name="annual_fundamentals")
    op.drop_index("idx_annual_fund_company_id", table_name="annual_fundamentals")
    op.drop_table("annual_fundamentals")

    op.drop_index("idx_companies_is_bank", table_name="companies")
    op.drop_index("idx_companies_sector_id", table_name="companies")
    op.drop_table("companies")

    op.drop_table("macro_snapshots")
    op.drop_table("sectors")
