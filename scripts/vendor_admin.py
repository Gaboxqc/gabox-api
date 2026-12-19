"""Create Vendor's admin account, or give an existing account a new password.

    python -m scripts.vendor_admin <username>                  # prompts twice
    python -m scripts.vendor_admin <username> --password-stdin # reads one line

If the account exists, its password is replaced, any lockout is lifted and every session it
had ends. If not, a new admin account is created. Run it with DATABASE_URL set to the
production database, like `alembic upgrade head`. The password is never shown or logged.
"""

import argparse
import sys
from datetime import UTC, datetime
from getpass import getpass

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from api.vendor.accounts import AccountError, _named, admin_change, clean_username, create_account
from api.vendor.models import Account


def set_admin_password(engine: Engine, username: str, password: str, now: datetime) -> str:
    """Reset the password of `username`, or create it as an admin. Says which it did."""
    with Session(engine) as session:
        account_id = session.scalar(select(Account.id).where(_named(clean_username(username))))
    if account_id is None:
        create_account(engine, username, password, now, is_admin=True)
        return f"Created the admin account {clean_username(username)}."
    admin_change(engine, account_id, password=password)
    return f"New password set for {clean_username(username)}. Its lockout and sessions are cleared."


def _read_password(from_stdin: bool) -> str | None:
    if from_stdin:
        return sys.stdin.readline().rstrip("\n")
    password = getpass("New password: ")
    if getpass("The same password again: ") != password:
        print("The two passwords are different. Nothing was changed.", file=sys.stderr)
        return None
    return password


def main(argv: list[str] | None = None, engine: Engine | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create or reset a Vendor admin login.")
    parser.add_argument("username")
    parser.add_argument("--password-stdin", action="store_true", help="Read it from stdin.")
    args = parser.parse_args(argv)
    password = _read_password(args.password_stdin)
    if password is None:
        return 1
    if engine is None:
        from api.core.database import engine as shared_engine

        engine = shared_engine
    try:
        print(set_admin_password(engine, args.username, password, datetime.now(UTC)))
    except AccountError as problem:
        print(f"{problem} Nothing was changed.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
