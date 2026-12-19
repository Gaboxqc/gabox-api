"""Accounts, passwords and login sessions. Passwords are hashed with Argon2. The browser holds a
random token; the database keeps only its SHA-256, so a copy of the database cannot log anyone in.
Sessions live in the database so that disabling an account ends its access at once (decision 006).
Ten wrong passwords within 15 minutes lock the account for 15 minutes (decision 019).
"""

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import ColumnElement, Engine, delete, func, select, update
from sqlalchemy.orm import Session
from sqlmodel import Session as SQLModelSession

from api.core.auth.sessions import load_valid_session
from api.vendor.models import Account, LoginSession

SESSION_LIFE = timedelta(days=30)
MIN_PASSWORD = 8
LOCK_AFTER = 10  # wrong passwords
LOCK_WINDOW = timedelta(minutes=15)  # counted within this long from the first of them
LOCK_TIME = timedelta(minutes=15)
USERNAME = re.compile(r"[a-z0-9._-]{1,50}")
START_MONEY = Decimal("100.00")  # what a new account has to spend, as requirements.md says
MAX_MONEY = Decimal("99999.99")  # the most the money column holds

_hasher = PasswordHasher()
# Checked when the username does not exist, so a wrong user takes as long as a wrong password.
_NOBODY = _hasher.hash(secrets.token_urlsafe(16))


class AccountError(ValueError):
    """A username or password that cannot be used."""


class BadUsername(AccountError):
    """A username with characters or a length that cannot be used."""


class UsernameTaken(AccountError):
    """Another account already has this name, perhaps with other capitals."""


class PasswordTooShort(AccountError):
    """A password with fewer than MIN_PASSWORD characters."""


@dataclass(frozen=True)
class SignedIn:
    """The account of the session that made the request. Never taken from the request itself."""

    id: int
    username: str
    is_admin: bool
    money_usd: Decimal


def clean_username(username: str) -> str:
    """The name as it is kept and shown: as typed, without spaces around it."""
    return username.strip()


def _named(name: str) -> ColumnElement[bool]:
    """Find an account by name without regard to capitals: "Ana" logs in as "ana"."""
    return func.lower(Account.username) == name.lower()


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD:
        raise PasswordTooShort(f"The password needs at least {MIN_PASSWORD} characters.")
    return _hasher.hash(password)


def password_is_right(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_account(
    engine: Engine, username: str, password: str, now: datetime, is_admin: bool = False
) -> int:
    """Add an account and return its id."""
    name = clean_username(username)
    if not USERNAME.fullmatch(name.lower()):
        raise BadUsername(
            "The username needs 1 to 50 letters, digits, dots, dashes or underscores."
        )
    password_hash = hash_password(password)
    with Session(engine) as session:
        if session.scalar(select(Account.id).where(_named(name))) is not None:
            raise UsernameTaken(f"There is already an account called {name}.")
        account = Account(
            username=name,
            password_hash=password_hash,
            is_admin=is_admin,
            disabled=False,
            money_usd=START_MONEY,
            failed_logins=0,
            created=now,
        )
        session.add(account)
        session.commit()
        return account.id


def log_in(engine: Engine, username: str, password: str, now: datetime) -> str | None:
    """Start a session and return its token, or None for a wrong user, a wrong password, a locked
    account or a disabled one, all alike and after the same work. Expired sessions are cleared on
    the way."""
    with Session(engine) as session:
        # The row stays locked until commit, so guesses sent together are all counted.
        account = session.scalars(
            select(Account).where(_named(clean_username(username))).with_for_update()
        ).first()
        if account is None:
            password_is_right(_NOBODY, password)
            return None
        right = password_is_right(account.password_hash, password)
        if account.locked_until is not None and account.locked_until > now:
            return None  # even the right password; tries during a lock do not make it longer
        if not right:
            _count_failure(account, now)
            session.commit()
            return None
        if account.disabled:
            return None
        account.failed_logins = 0
        account.first_failed_at = None
        account.locked_until = None
        if _hasher.check_needs_rehash(account.password_hash):
            account.password_hash = _hasher.hash(password)
        session.execute(delete(LoginSession).where(LoginSession.expires <= now))
        token = secrets.token_urlsafe(32)
        session.add(
            LoginSession(
                token_hash=token_hash(token), account_id=account.id, expires=now + SESSION_LIFE
            )
        )
        session.commit()
        return token


def _count_failure(account: Account, now: datetime) -> None:
    """Count a wrong password. Failures older than LOCK_WINDOW start a new count."""
    if account.first_failed_at is None or now - account.first_failed_at >= LOCK_WINDOW:
        account.failed_logins = 0
        account.first_failed_at = now
    account.failed_logins += 1
    if account.failed_logins >= LOCK_AFTER:
        account.locked_until = now + LOCK_TIME
        account.failed_logins = 0
        account.first_failed_at = None


def log_out(engine: Engine, token: str) -> None:
    with Session(engine) as session:
        session.execute(delete(LoginSession).where(LoginSession.token_hash == token_hash(token)))
        session.commit()


def signed_in(engine: Engine, token: str, now: datetime) -> SignedIn | None:
    """The account of a live session, or None if the token is unknown, expired or its account is
    disabled."""
    with Session(engine) as session:
        account = session.scalars(
            select(Account)
            .join(LoginSession, LoginSession.account_id == Account.id)
            .where(
                LoginSession.token_hash == token_hash(token),
                LoginSession.expires > now,
                Account.disabled.is_(False),
            )
        ).first()
        if account is None:
            return None
        return SignedIn(
            id=account.id,
            username=account.username,
            is_admin=account.is_admin,
            money_usd=account.money_usd,
        )


def dashboard_admin(engine: Engine, dashboard_token: str, now: datetime) -> SignedIn | None:
    """Gabriel signed in to his portfolio dashboard is Vendor's admin, as StatPitch also counts
    him. The Vendor admin account with his username stands for him, made the first time if there
    is none. None if the dashboard session is not live, or if that name belongs to a seller or a
    disabled account: a seller never becomes admin because of a name."""
    with SQLModelSession(engine) as db:
        dashboard = load_valid_session(db, dashboard_token)
        if dashboard is None or not dashboard.user.is_active:
            return None
        name = clean_username(dashboard.user.username)
    with Session(engine) as session:
        account = session.scalars(select(Account).where(_named(name))).first()
        if account is None:
            try:
                # A password nobody knows: this account is only reached through the dashboard,
                # unless scripts/vendor_admin.py gives it one.
                create_account(engine, name, secrets.token_urlsafe(32), now, is_admin=True)
            except AccountError:
                return None  # a name Vendor cannot use, or made by another request just now
            account = session.scalars(select(Account).where(_named(name))).first()
        if account is None or not account.is_admin or account.disabled:
            return None
        return SignedIn(
            id=account.id,
            username=account.username,
            is_admin=True,
            money_usd=account.money_usd,
        )


def set_money(engine: Engine, account_id: int, money_usd: Decimal) -> None:
    """Change how much the seller has to spend. Whole cents, from $0 to MAX_MONEY."""
    whole_cents = money_usd.is_finite() and money_usd == money_usd.quantize(Decimal("0.01"))
    if not whole_cents or not Decimal(0) <= money_usd <= MAX_MONEY:
        raise AccountError(f"The money must be between $0 and ${MAX_MONEY}, in whole cents.")
    with Session(engine) as session:
        session.execute(update(Account).where(Account.id == account_id).values(money_usd=money_usd))
        session.commit()


class WrongPassword(AccountError):
    """The current password given to change it is not the right one."""


def change_password(
    engine: Engine, account_id: int, current: str, new: str, keep_token: str
) -> None:
    """Change the seller's own password. Needs the current one, so a browser left open is not
    enough to take the account. Every other session of the account ends; this one stays."""
    with Session(engine) as session:
        account = session.get(Account, account_id, with_for_update=True)
        if account is None or not password_is_right(account.password_hash, current):
            raise WrongPassword("The current password is wrong.")
        account.password_hash = hash_password(new)
        session.execute(
            delete(LoginSession).where(
                LoginSession.account_id == account_id,
                LoginSession.token_hash != token_hash(keep_token),
            )
        )
        session.commit()


@dataclass(frozen=True)
class Listed:
    """An account as the admin sees it in the list: never its money."""

    id: int
    username: str
    is_admin: bool
    disabled: bool


def list_accounts(engine: Engine) -> list[Listed]:
    """Every account, by name, for the admin."""
    with Session(engine) as session:
        return [
            Listed(id=a.id, username=a.username, is_admin=a.is_admin, disabled=a.disabled)
            for a in session.scalars(select(Account).order_by(func.lower(Account.username)))
        ]


def admin_change(
    engine: Engine, account_id: int, password: str | None = None, disabled: bool | None = None
) -> Listed | None:
    """The admin resets a password, disables or enables an account, or both. A new password or
    a disable deletes every session of the account at once; a new password also lifts a lockout,
    so a seller who forgot it can log in with the new one. None if there is no such account."""
    password_hash = hash_password(password) if password is not None else None
    with Session(engine) as session:
        account = session.get(Account, account_id, with_for_update=True)
        if account is None:
            return None
        if password_hash is not None:
            account.password_hash = password_hash
            account.failed_logins = 0
            account.first_failed_at = None
            account.locked_until = None
        if disabled is not None:
            account.disabled = disabled
        if password_hash is not None or disabled:
            session.execute(delete(LoginSession).where(LoginSession.account_id == account_id))
        session.commit()
        return Listed(
            id=account.id,
            username=account.username,
            is_admin=account.is_admin,
            disabled=account.disabled,
        )
