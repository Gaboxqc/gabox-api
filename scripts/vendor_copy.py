"""Copy Vendor's data from its old database into this API's vendor_ tables, once.

Vendor moved here from its own database (decision 032 in the Vendor repo). This
copies every row, ids included, so purchases, prices and matches keep pointing
at the right products and accounts. Login sessions are copied too: the cookie
keeps its address and path, so nobody has to log in again.

    python -m scripts.vendor_copy --from "postgresql://..."             # check only
    python -m scripts.vendor_copy --from "postgresql://..." --copy      # copy

DATABASE_URL (from .env) is where the rows go. Run `alembic upgrade head` there
first. The old database is only read, never changed. The copy runs in one
transaction and refuses to start if any vendor_ table already has a row other
than the settings, so running it twice cannot double anything.

Take a backup of the old database first (`python run.py backup` in the Vendor
repo), and stop the old service's search, so nothing changes while copying.
"""

import argparse
import sys

from sqlalchemy import Engine, MetaData, create_engine, func, insert, select, text
from sqlalchemy.engine import Connection

from api.core.database import engine as new_engine
from api.vendor.models import Base, RuleSettings

# Parents before children, so every foreign key finds its row.
ORDER = (
    "account",
    "session",
    "settings",
    "product",
    "deal",
    "shop_item",
    "match",
    "source_run",
    "typed_price",
    "purchase",
    "sale",
)


def _old_engine(url: str) -> Engine:
    for prefix in ("postgresql+psycopg://", "postgres://"):
        if url.startswith(prefix):
            url = "postgresql://" + url.removeprefix(prefix)
    return create_engine(url)


def count_rows(connection: Connection, metadata: MetaData, names: dict[str, str]) -> dict[str, int]:
    return {
        short: connection.scalar(select(func.count()).select_from(metadata.tables[full])) or 0
        for short, full in names.items()
    }


def copy(old: Engine, new: Engine, write: bool) -> dict[str, int]:
    """Copy every row and return how many each table had. With `write` False nothing is
    written: it only checks that both sides are ready and counts what would be copied."""
    old_metadata = MetaData()
    old_metadata.reflect(old, only=list(ORDER))
    new_names = {short: f"vendor_{short}" for short in ORDER}

    with old.connect() as source, new.begin() as target:
        counts = count_rows(source, old_metadata, dict(zip(ORDER, ORDER, strict=True)))
        already = count_rows(target, Base.metadata, new_names)
        already.pop("settings")
        if any(already.values()):
            raise SystemExit(
                f"The vendor_ tables already have rows ({already}). Nothing was copied."
            )
        if not write:
            return counts
        for short in ORDER:
            table = Base.metadata.tables[new_names[short]]
            rows = [
                dict(row._mapping) for row in source.execute(select(old_metadata.tables[short]))
            ]
            if short == "settings":
                target.execute(RuleSettings.__table__.delete())
            if rows:
                target.execute(insert(table), rows)
            if "id" in table.c and target.dialect.name == "postgresql":
                # The copied ids were given explicitly, so move each counter past them.
                target.execute(
                    text(
                        f"SELECT setval(pg_get_serial_sequence('{table.name}', 'id'),"
                        f" COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM {table.name}"
                    )
                )
        return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Copy Vendor's data from its old database.")
    parser.add_argument("--from", dest="old_url", required=True, help="The old database's URL.")
    parser.add_argument("--copy", action="store_true", help="Copy. Without it, only check.")
    args = parser.parse_args()

    counts = copy(_old_engine(args.old_url), new_engine, write=args.copy)
    for table, count in counts.items():
        print(f"  {table:<12} {count}")
    print("Copied." if args.copy else "Checked only. Add --copy to copy.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
