"""p12_scoring_hygiene

Add listing_status + listing_status_as_of to companies;
add data_quality_score to composite_scores;
extend signal column to String(30) and update check constraint.

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-07-06

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3d4e5f6a7b8"
down_revision: str | None = "b2c3d4e5f6a7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ── companies: listing_status columns ─────────────────────────────────────
    op.add_column(
        "companies",
        sa.Column(
            "listing_status",
            sa.String(20),
            server_default="NORMAL",
            nullable=False,
        ),
    )
    op.add_column(
        "companies",
        sa.Column("listing_status_as_of", sa.Date(), nullable=True),
    )

    # ── composite_scores: data_quality_score + wider signal column ────────────
    op.add_column(
        "composite_scores",
        sa.Column("data_quality_score", sa.Numeric(6, 2), nullable=True),
    )

    # Extend signal from VARCHAR(10) to VARCHAR(30) for INSUFFICIENT_RELIABLE_DATA
    op.alter_column(
        "composite_scores",
        "signal",
        type_=sa.String(30),
        existing_nullable=False,
    )

    # Drop old check constraint and recreate with the new value
    op.drop_constraint("ck_composite_signal", "composite_scores", type_="check")
    op.create_check_constraint(
        "ck_composite_signal",
        "composite_scores",
        "signal IN ('BUY','HOLD','SELL','INSUFFICIENT_RELIABLE_DATA')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_composite_signal", "composite_scores", type_="check")
    op.create_check_constraint(
        "ck_composite_signal",
        "composite_scores",
        "signal IN ('BUY','HOLD','SELL')",
    )
    op.alter_column(
        "composite_scores",
        "signal",
        type_=sa.String(10),
        existing_nullable=False,
    )
    op.drop_column("composite_scores", "data_quality_score")
    op.drop_column("companies", "listing_status_as_of")
    op.drop_column("companies", "listing_status")
