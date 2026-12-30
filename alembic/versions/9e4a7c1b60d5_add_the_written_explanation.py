"""Store the written explanation of a match

Revision ID: 9e4a7c1b60d5
Revises: 2b6d9f41c8a3
Create Date: 2026-12-30 00:00:00.000000

Two empty columns on `statpitch_fixture`: the text, and who wrote it. No row
changes; the next sync fills them. The code that ran before this keeps working on
it, so it can go first.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9e4a7c1b60d5"
down_revision: str | Sequence[str] | None = "2b6d9f41c8a3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("statpitch_fixture", sa.Column("explanation_text", sa.String(), nullable=True))
    op.add_column("statpitch_fixture", sa.Column("explanation_source", sa.String(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("statpitch_fixture", "explanation_source")
    op.drop_column("statpitch_fixture", "explanation_text")
