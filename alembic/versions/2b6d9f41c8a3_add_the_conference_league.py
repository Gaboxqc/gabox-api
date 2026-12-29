"""Add the Conference League to the registry

Revision ID: 2b6d9f41c8a3
Revises: 7c3e9a15d2f8
Create Date: 2026-12-29 08:30:00.000000

One new row, no schema change. `statpitch_fixture`, `statpitch_settled_bet` and
the match of the day all have a foreign key onto this registry, so the first sync
that meets a Conference League match fails unless the row is already there. **Run
this before deploying the code that syncs it.**

It adds nothing on a database built from scratch: `a1f5c62b70e4` seeds from
`leagues.ALL_COMPETITIONS`, which already names it (see `d8b1c37e4a05`).
"""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "2b6d9f41c8a3"
down_revision: str | Sequence[str] | None = "7c3e9a15d2f8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Written out, not imported from `leagues.py`: a migration must keep doing the
# same thing whatever the constants become.
_COMPETITION = {
    "competition_id": "UEFA.UECL",
    "name": "UEFA Conference League",
    "short_name": "Conference League",
    "slug": "uefa.europa.conf",
}

_REFERENCING_TABLES = (
    "statpitch_fixture",
    "statpitch_settled_bet",
    "statpitch_match_of_the_day",
)


def upgrade() -> None:
    """Upgrade schema."""
    op.get_bind().execute(
        sa.text(
            "INSERT INTO statpitch_competition "
            "(competition_id, name, short_name, espn_slug, created_at) "
            "SELECT :competition_id, :name, :short_name, :slug, :created "
            "WHERE NOT EXISTS ("
            "  SELECT 1 FROM statpitch_competition WHERE competition_id = :competition_id"
            ")"
        ),
        {
            **_COMPETITION,
            "created": datetime.now(UTC).replace(tzinfo=None).isoformat(sep=" "),
        },
    )


def downgrade() -> None:
    """Downgrade schema. The row stays if a match, a bet or a pick refers to it."""
    unused = " ".join(
        f"AND NOT EXISTS (SELECT 1 FROM {table} WHERE competition_id = :competition_id)"
        for table in _REFERENCING_TABLES
    )
    op.get_bind().execute(
        sa.text(
            f"DELETE FROM statpitch_competition WHERE competition_id = :competition_id {unused}"
        ),
        {"competition_id": _COMPETITION["competition_id"]},
    )
