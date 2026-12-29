"""Store the pick labels and how the picks did

Revision ID: 7c3e9a15d2f8
Revises: 5d0f2b8c4e17
Create Date: 2026-12-29 03:00:00.000000

- `statpitch_selection` gains the label of a pick and whether it is shown. Both
  are null on the rows already stored, and the next sync fills them.
- `statpitch_pick_performance` is a copy of the pick totals on StatPitch's
  `/performance`, replaced by every sync.
- `statpitch_settled_bet` allows two different picks on one match. It allowed
  one per series, so the second was never settled. No row changes.

The code that ran before this keeps working on it, so it can go first.

Reversing it fails if a match has two settled picks of the same series. That is
on purpose: the alternative is deleting settled bets.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7c3e9a15d2f8"
down_revision: str | Sequence[str] | None = "5d0f2b8c4e17"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("statpitch_selection", sa.Column("evidence", sa.String(), nullable=True))
    op.add_column("statpitch_selection", sa.Column("shown", sa.Boolean(), nullable=True))

    op.create_table(
        "statpitch_pick_performance",
        sa.Column("evidence", sa.String(length=16), nullable=False),
        sa.Column("picks", sa.Integer(), nullable=False),
        sa.Column("settled", sa.Integer(), nullable=False),
        sa.Column("average_gain", sa.Float(), nullable=True),
        sa.Column("gain_margin", sa.Float(), nullable=True),
        sa.Column("profit_units", sa.Float(), nullable=True),
        sa.Column("average_return", sa.Float(), nullable=True),
        sa.Column("minimum_picks", sa.Integer(), nullable=False),
        sa.Column("minimum_reached", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("evidence"),
    )

    # The wider rule first, so there is no moment without one.
    with op.batch_alter_table("statpitch_settled_bet") as batch:
        batch.create_unique_constraint(
            "uq_statpitch_settled_fixture_basis_selection",
            ["fixture_id", "basis", "selection"],
        )
        batch.drop_constraint("uq_statpitch_settled_fixture_basis", type_="unique")


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("statpitch_settled_bet") as batch:
        batch.create_unique_constraint(
            "uq_statpitch_settled_fixture_basis", ["fixture_id", "basis"]
        )
        batch.drop_constraint("uq_statpitch_settled_fixture_basis_selection", type_="unique")

    op.drop_table("statpitch_pick_performance")
    op.drop_column("statpitch_selection", "shown")
    op.drop_column("statpitch_selection", "evidence")
