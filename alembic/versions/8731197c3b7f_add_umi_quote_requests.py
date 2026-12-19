"""Add Umi's quote requests

Revision ID: 8731197c3b7f
Revises: 8f358e73fcef
Create Date: 2026-12-19 19:20:00.000000

The landing page at gabrielmayorga.dev/umi lets people ask for a quote on a
custom companion: name, email, who she should be and which languages. One row
per request; asking twice is two rows.

Additive: a new table and nothing else.
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8731197c3b7f"
down_revision: str | Sequence[str] | None = "8f358e73fcef"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "umi_quote_request",
        sa.Column("name", sqlmodel.sql.sqltypes.AutoString(length=100), nullable=False),
        sa.Column("email", sqlmodel.sql.sqltypes.AutoString(length=254), nullable=False),
        sa.Column("description", sqlmodel.sql.sqltypes.AutoString(length=2000), nullable=False),
        sa.Column("languages", sqlmodel.sql.sqltypes.AutoString(length=200), nullable=False),
        sa.Column("lang", sqlmodel.sql.sqltypes.AutoString(length=2), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_umi_quote_request_created_at"), "umi_quote_request", ["created_at"], unique=False
    )
    op.create_index(op.f("ix_umi_quote_request_email"), "umi_quote_request", ["email"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_umi_quote_request_email"), table_name="umi_quote_request")
    op.drop_index(op.f("ix_umi_quote_request_created_at"), table_name="umi_quote_request")
    op.drop_table("umi_quote_request")
