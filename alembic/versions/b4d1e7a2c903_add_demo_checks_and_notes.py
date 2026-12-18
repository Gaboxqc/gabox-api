"""Add demo checks and notes for the dashboard

Revision ID: b4d1e7a2c903
Revises: a7c2e9f4b610
Create Date: 2026-12-18 20:46:00.000000

Two admin-only tables behind the dashboard's Overview page: one row per ping of
a project's live demo (kept for 7 days), and short notes the owner leaves for
later. Both are new, so nothing existing changes.
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b4d1e7a2c903"
down_revision: str | Sequence[str] | None = "a7c2e9f4b610"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "portfolio_note",
        sa.Column("text", sqlmodel.sql.sqltypes.AutoString(length=500), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("done", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "portfolio_demo_check",
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("response_ms", sa.Integer(), nullable=True),
        sa.Column("error", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("checked_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["portfolio_project.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_portfolio_demo_check_checked_at"),
        "portfolio_demo_check",
        ["checked_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_portfolio_demo_check_project_id"),
        "portfolio_demo_check",
        ["project_id"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_portfolio_demo_check_project_id"), table_name="portfolio_demo_check")
    op.drop_index(op.f("ix_portfolio_demo_check_checked_at"), table_name="portfolio_demo_check")
    op.drop_table("portfolio_demo_check")
    op.drop_table("portfolio_note")
