"""Add StatPitch's performance totals

Revision ID: 5d0f2b8c4e17
Revises: 8731197c3b7f
Create Date: 2026-12-28 10:00:00.000000

A copy of what StatPitch publishes on `/performance`: how its saved predictions
did against the closing odds. One row for the total, one per competition and one
per model. The daily sync replaces every row, so dropping the table loses
nothing that the next sync does not bring back.

Additive: a new table and nothing else.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5d0f2b8c4e17"
down_revision: str | Sequence[str] | None = "8731197c3b7f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "statpitch_performance",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("key", sa.String(length=80), nullable=False),
        sa.Column("matches", sa.Integer(), nullable=False),
        sa.Column("log_loss", sa.Float(), nullable=True),
        sa.Column("brier", sa.Float(), nullable=True),
        sa.Column("matches_with_odds", sa.Integer(), nullable=False),
        sa.Column("market_log_loss", sa.Float(), nullable=True),
        sa.Column("gap", sa.Float(), nullable=True),
        sa.Column("gap_margin", sa.Float(), nullable=True),
        sa.Column("minimum_matches", sa.Integer(), nullable=False),
        sa.Column("minimum_reached", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope", "key", name="uq_statpitch_performance_scope_key"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("statpitch_performance")
