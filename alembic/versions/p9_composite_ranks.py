"""p9_composite_ranks

Add universe_rank and sector_rank columns to composite_scores.

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-06-29

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b2c3d4e5f6a7"
down_revision: str | None = "a1b2c3d4e5f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "composite_scores",
        sa.Column("universe_rank", sa.Integer(), nullable=True),
    )
    op.add_column(
        "composite_scores",
        sa.Column("sector_rank", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("composite_scores", "sector_rank")
    op.drop_column("composite_scores", "universe_rank")
