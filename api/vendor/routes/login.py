"""`POST /api/login`, `POST /api/logout` and `GET /api/me`. `current_account` is what every private
endpoint depends on: no live session, no answer but 401. `current_admin` adds 403 for sellers."""

import re
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Cookie, Depends, Response
from pydantic import BaseModel
from sqlalchemy import Engine

from api.core.config import settings
from api.vendor import accounts
from api.vendor.accounts import SignedIn
from api.vendor.routes import ApiError, get_clock, get_engine, public_url

COOKIE = "vendor_session"


def cookie_path() -> str:
    """Behind the personal site the cookie stays under /vendor, so the other apps on that domain
    never receive it."""
    url = public_url()
    return (urlsplit(url).path or "/") if url else "/"


public = APIRouter()
private = APIRouter()


def current_account(
    engine: Annotated[Engine, Depends(get_engine)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    vendor_session: Annotated[str | None, Cookie()] = None,
    dashboard_session: Annotated[str | None, Cookie(alias=settings.session_cookie_name)] = None,
) -> SignedIn:
    """A Vendor login first; else Gabriel's portfolio dashboard login, which is Vendor's admin.
    The screens call the API's own address, so the browser sends the dashboard's cookie."""
    now = clock()
    account = accounts.signed_in(engine, vendor_session, now) if vendor_session else None
    if account is None and dashboard_session:
        account = accounts.dashboard_admin(engine, dashboard_session, now)
    if account is None:
        raise ApiError(401, "not_logged_in", "Log in first.")
    return account


def current_admin(account: Annotated[SignedIn, Depends(current_account)]) -> SignedIn:
    """The session's account, if it is the admin. A seller gets 403."""
    if not account.is_admin:
        raise ApiError(403, "admin_only", "Only the admin can do this.")
    return account


class Credentials(BaseModel):
    username: str
    password: str


class Me(BaseModel):
    username: str
    is_admin: bool
    money_usd: str


def me_of(account: SignedIn) -> Me:
    return Me(
        username=account.username, is_admin=account.is_admin, money_usd=f"{account.money_usd:.2f}"
    )


class MeChange(BaseModel):
    """Either or both: new money, or a new password with the current one."""

    money_usd: str | None = None
    current_password: str | None = None
    new_password: str | None = None


# Dollars as text, as JSON carries money: "50", "50.5" or "50.25".
MONEY_TEXT = re.compile(r"[0-9]{1,5}(\.[0-9]{1,2})?")


@public.post("/login")
def login(
    credentials: Credentials,
    response: Response,
    engine: Annotated[Engine, Depends(get_engine)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> Me:
    """Start a session. A wrong user and a wrong password get the same answer."""
    now = clock()
    token = accounts.log_in(engine, credentials.username, credentials.password, now)
    account = accounts.signed_in(engine, token, now) if token else None
    if token is None or account is None:
        raise ApiError(401, "wrong_login", "The username or the password is wrong.")
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(accounts.SESSION_LIFE.total_seconds()),
        path=cookie_path(),
        secure=True,
        httponly=True,
        samesite="lax",
    )
    return me_of(account)


@private.post("/logout", status_code=204)
def logout(
    response: Response,
    engine: Annotated[Engine, Depends(get_engine)],
    vendor_session: Annotated[str | None, Cookie()] = None,
) -> None:
    """End this browser's session. `current_account` has already checked it."""
    if vendor_session:
        accounts.log_out(engine, vendor_session)
    response.delete_cookie(COOKIE, path=cookie_path(), secure=True, httponly=True, samesite="lax")


@private.get("/me")
def get_me(account: Annotated[SignedIn, Depends(current_account)]) -> Me:
    """Who is logged in, and how much money they have to spend."""
    return me_of(account)


@private.patch("/me")
def change_me(
    change: MeChange,
    account: Annotated[SignedIn, Depends(current_account)],
    engine: Annotated[Engine, Depends(get_engine)],
    vendor_session: Annotated[str | None, Cookie()] = None,
) -> Me:
    """Change your own money, password, or both. The account is the session's, never the
    request's. A new password needs the current one, and ends every other session."""
    if change.money_usd is None and change.new_password is None:
        raise ApiError(422, "nothing_to_change", "Send money_usd, new_password or both.")
    money = None
    if change.money_usd is not None:
        if not MONEY_TEXT.fullmatch(change.money_usd):
            raise ApiError(
                422, "money_looks_wrong", f"The money must be between $0 and ${accounts.MAX_MONEY}."
            )
        money = Decimal(change.money_usd)
    if change.new_password is not None:
        if len(change.new_password) < accounts.MIN_PASSWORD:
            raise ApiError(
                422,
                "password_too_short",
                f"The password needs at least {accounts.MIN_PASSWORD} characters.",
            )
        try:
            accounts.change_password(
                engine,
                account.id,
                change.current_password or "",
                change.new_password,
                vendor_session or "",
            )
        except accounts.WrongPassword as wrong:
            raise ApiError(403, "wrong_password", str(wrong)) from wrong
    if money is not None:
        accounts.set_money(engine, account.id, money)
        # The account as it is now. Not looked up again by the Vendor cookie: with the dashboard
        # login there is none.
        account = replace(account, money_usd=money)
    return me_of(account)
