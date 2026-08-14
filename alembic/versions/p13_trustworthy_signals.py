"""p13_trustworthy_signals

Add pillar_coverage (JSONB) + confidence to composite_scores;
create watchlist_items table for the single-user watchlist.

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-07-19

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "d4e5f6a7b8c9"
down_revision: str | None = "c3d4e5f6a7b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ── composite_scores: coverage metadata + confidence tier ─────────────────
    op.add_column(
        "composite_scores",
        sa.Column("pillar_coverage", JSONB(), nullable=True),
    )
    op.add_column(
        "composite_scores",
        sa.Column("confidence", sa.String(12), nullable=True),
    )

    # ── watchlist_items ────────────────────────────────────────────────────────
    op.create_table(
        "watchlist_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "company_id",
            sa.Integer(),
            sa.ForeignKey("companies.id"),
            nullable=False,
        ),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("score_at_add", sa.Numeric(6, 2), nullable=True),
        sa.Column("signal_at_add", sa.String(30), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("company_id", name="uq_watchlist_items_company"),
    )


def downgrade() -> None:
    op.drop_table("watchlist_items")
    op.drop_column("composite_scores", "confidence")
    op.drop_column("composite_scores", "pillar_coverage")
