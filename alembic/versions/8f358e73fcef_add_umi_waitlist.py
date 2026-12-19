"""Add Umi's waitlist

Revision ID: 8f358e73fcef
Revises: c2a7e5d91f04
Create Date: 2026-12-19 19:07:51.936995

The landing page at gabrielmayorga.dev/umi collects emails for a waitlist. One
row per address, stored lowercased and unique, so signing up twice refreshes
the row instead of adding one.

Additive: a new table and nothing else.
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8f358e73fcef"
down_revision: str | Sequence[str] | None = "c2a7e5d91f04"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "umi_waitlist_signup",
        sa.Column("email", sqlmodel.sql.sqltypes.AutoString(length=254), nullable=False),
        sa.Column("lang", sqlmodel.sql.sqltypes.AutoString(length=2), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_umi_waitlist_signup_created_at"),
        "umi_waitlist_signup",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_umi_waitlist_signup_email"), "umi_waitlist_signup", ["email"], unique=True
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_umi_waitlist_signup_email"), table_name="umi_waitlist_signup")
    op.drop_index(op.f("ix_umi_waitlist_signup_created_at"), table_name="umi_waitlist_signup")
    op.drop_table("umi_waitlist_signup")
