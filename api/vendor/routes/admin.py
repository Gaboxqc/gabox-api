"""Administrar (task 18). Admin only: `GET` and `POST /api/accounts`, `PATCH /api/accounts/{id}`.
The shared settings: `GET /api/settings` for everyone, `PATCH /api/settings` for the admin.

Every admin route depends on `current_admin`, which runs before the body is read, so a seller gets
403 whatever they send."""

import re
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from api.vendor import accounts, rule, settings
from api.vendor.accounts import SignedIn
from api.vendor.routes import ApiError, get_clock, get_engine
from api.vendor.routes.login import current_admin

router = APIRouter()
ADMIN = [Depends(current_admin)]


# Accounts


class AccountRow(BaseModel):
    """An account in the admin's list. Never its money: that is the seller's business."""

    id: int
    username: str
    is_admin: bool
    disabled: bool


class Accounts(BaseModel):
    items: list[AccountRow]


class NewAccount(BaseModel):
    username: str
    password: str


class AccountChange(BaseModel):
    """Either or both: a new password, or disabled true or false."""

    password: str | None = None
    disabled: bool | None = None


def row_of(account: accounts.Listed) -> AccountRow:
    return AccountRow(
        id=account.id,
        username=account.username,
        is_admin=account.is_admin,
        disabled=account.disabled,
    )


def password_long_enough(password: str) -> None:
    if len(password) < accounts.MIN_PASSWORD:
        raise ApiError(
            422,
            "password_too_short",
            f"The password needs at least {accounts.MIN_PASSWORD} characters.",
        )


@router.get("/accounts", dependencies=ADMIN)
def get_accounts(engine: Annotated[Engine, Depends(get_engine)]) -> Accounts:
    """Every account, by name."""
    return Accounts(items=[row_of(a) for a in accounts.list_accounts(engine)])


@router.post("/accounts", dependencies=ADMIN, status_code=201)
def post_account(
    new: NewAccount,
    engine: Annotated[Engine, Depends(get_engine)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> AccountRow:
    """Create a seller with a first password, which the admin gives them. Starts with $100."""
    password_long_enough(new.password)
    try:
        account_id = accounts.create_account(engine, new.username, new.password, clock())
    except accounts.UsernameTaken as taken:
        raise ApiError(409, "username_taken", str(taken)) from taken
    except accounts.AccountError as bad:
        raise ApiError(422, "username_looks_wrong", str(bad)) from bad
    return AccountRow(
        id=account_id,
        username=accounts.clean_username(new.username),
        is_admin=False,
        disabled=False,
    )


@router.patch("/accounts/{account_id}")
def patch_account(
    account_id: int,
    change: AccountChange,
    admin: Annotated[SignedIn, Depends(current_admin)],
    engine: Annotated[Engine, Depends(get_engine)],
) -> AccountRow:
    """Reset a password, disable or enable an account. Either ends its sessions at once, except
    enabling. Not on the admin's own account: their password is in Cuenta, and disabling it would
    leave nobody to enable it."""
    if change.password is None and change.disabled is None:
        raise ApiError(422, "nothing_to_change", "Send password, disabled or both.")
    if account_id == admin.id:
        raise ApiError(422, "not_yourself", "Change your own account in Cuenta.")
    if change.password is not None:
        password_long_enough(change.password)
    changed = accounts.admin_change(engine, account_id, change.password, change.disabled)
    if changed is None:
        raise ApiError(404, "not_found", "There is no such account.")
    return row_of(changed)


# Settings


class SharedSettings(BaseModel):
    """The rule's numbers as text, as JSON carries money. Shares are percentages: "25.00"."""

    shipping_per_lb_usd: str
    phone_shipping_usd: str
    profit_percent: str
    min_profit_usd: str
    under_cheapest_percent: str
    sale_cost_usd: str
    nio_per_usd: str


class SettingsChange(BaseModel):
    """Only the settings to change."""

    shipping_per_lb_usd: str | None = None
    phone_shipping_usd: str | None = None
    profit_percent: str | None = None
    min_profit_usd: str | None = None
    under_cheapest_percent: str | None = None
    sale_cost_usd: str | None = None
    nio_per_usd: str | None = None


# API name: (name in rule.Settings, multiplier from the rule's number to the API's, places shown)
API_NAMES: dict[str, tuple[str, int, int]] = {
    "shipping_per_lb_usd": ("shipping_per_lb", 1, 2),
    "phone_shipping_usd": ("phone_shipping", 1, 2),
    "profit_percent": ("profit_share", 100, 2),
    "min_profit_usd": ("min_profit", 1, 2),
    "under_cheapest_percent": ("under_cheapest", 100, 2),
    "sale_cost_usd": ("sale_cost", 1, 2),
    "nio_per_usd": ("nio_per_usd", 1, 4),
}
NUMBER_TEXT = re.compile(r"[0-9]{1,6}(\.[0-9]{1,4})?")


def shown(current: rule.Settings) -> SharedSettings:
    values = {}
    for api_name, (name, times, places) in API_NAMES.items():
        value: Decimal = getattr(current, name) * times
        values[api_name] = f"{value:.{places}f}"
    return SharedSettings(**values)


@router.get("/settings")
def get_settings(engine: Annotated[Engine, Depends(get_engine)]) -> SharedSettings:
    """The numbers the buying rule uses now. Everyone with a session can read them."""
    with Session(engine) as session:
        return shown(settings.load(session))


@router.patch("/settings", dependencies=ADMIN)
def patch_settings(
    change: SettingsChange, engine: Annotated[Engine, Depends(get_engine)]
) -> SharedSettings:
    """Change some of the shared settings. Comprar uses them from its next load, for everyone."""
    changes: dict[str, Decimal] = {}
    for api_name, text in change.model_dump(exclude_none=True).items():
        name, times, _ = API_NAMES[api_name]
        if not NUMBER_TEXT.fullmatch(text):
            raise ApiError(422, "setting_looks_wrong", f"{api_name} is not a number.")
        changes[name] = Decimal(text) / times
    if not changes:
        raise ApiError(422, "nothing_to_change", "Send at least one setting.")
    try:
        return shown(settings.change(engine, changes))
    except settings.SettingError as wrong:
        api_name = next(a for a, (n, _, _) in API_NAMES.items() if n == wrong.name)
        raise ApiError(
            422, "setting_looks_wrong", f"{api_name} is outside what it can be."
        ) from wrong
