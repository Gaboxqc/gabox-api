"""Add a position to portfolio projects

Revision ID: a7c2e9f4b610
Revises: e4c7092ab1d3
Create Date: 2026-12-18 09:00:00.000000

Lets the dashboard choose the order projects are listed in, such as the
portfolio's featured showcase. Lower comes first and ties fall back to id, so
every existing row gets 0 and keeps the order it had before.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7c2e9f4b610"
down_revision: str | Sequence[str] | None = "e4c7092ab1d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "portfolio_project",
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("portfolio_project", "position")
