"""Administrar (task 18): accounts and shared settings, against the test database. Passwords are
made fresh for each run: the repo is public."""

import secrets
from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, func, select, update
from sqlalchemy.orm import Session

from alembic import command
from api.vendor import settings
from api.vendor.accounts import create_account, set_money
from api.vendor.app import app
from api.vendor.models import Account, LoginSession, RuleSettings
from api.vendor.routes import get_clock, get_engine
from api.vendor.rule import DEFAULT_SETTINGS
from tests.vendor.common import NOW
from tests.vendor.test_vendor_api import add_find

REPO_ROOT = Path(__file__).resolve().parents[2]

PASSWORD = secrets.token_urlsafe(12)
NEW_PASSWORD = secrets.token_urlsafe(12)

# Every route only the admin may use, with a body that would work for the admin.
ADMIN_ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("GET", "/api/accounts", None),
    ("POST", "/api/accounts", {"username": "luis", "password": NEW_PASSWORD}),
    ("PATCH", "/api/accounts/{seller}", {"disabled": True}),
    ("PATCH", "/api/accounts/{seller}", {"password": NEW_PASSWORD}),
    ("PATCH", "/api/settings", {"shipping_per_lb_usd": "8.00"}),
]


def browser(username: str, password: str = PASSWORD) -> TestClient:
    """A browser logged in as `username`. HTTPS, because the session cookie is Secure."""
    client = TestClient(app, base_url="https://testserver")
    response = client.post("/api/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return client


def can_log_in(username: str, password: str) -> bool:
    client = TestClient(app, base_url="https://testserver")
    response = client.post("/api/login", json={"username": username, "password": password})
    return bool(response.status_code == 200)


@pytest.fixture
def ids(database: Engine) -> Iterator[dict[str, int]]:
    """An admin, "gabriel", and a seller, "ana", both with PASSWORD."""
    app.dependency_overrides[get_engine] = lambda: database
    app.dependency_overrides[get_clock] = lambda: lambda: NOW
    admin = create_account(database, "Gabriel", PASSWORD, NOW, is_admin=True)
    seller = create_account(database, "Ana", PASSWORD, NOW)
    yield {"admin": admin, "seller": seller}
    app.dependency_overrides.clear()


@pytest.fixture
def admin(ids: dict[str, int]) -> TestClient:
    return browser("gabriel")


@pytest.fixture
def seller(ids: dict[str, int]) -> TestClient:
    return browser("ana")


def snapshot(engine: Engine) -> tuple[Any, ...]:
    """Everything an admin route could change."""
    with Session(engine) as session:
        return (
            session.execute(
                select(
                    Account.id, Account.username, Account.password_hash, Account.disabled
                ).order_by(Account.id)
            ).all(),
            session.scalar(select(func.count()).select_from(LoginSession)),
            session.execute(select(RuleSettings.shipping_per_lb)).all(),
        )


# Who may use Administrar


@pytest.mark.parametrize(("method", "path", "body"), ADMIN_ROUTES)
def test_a_seller_gets_403_on_all_of_it_and_nothing_changes(
    seller: TestClient,
    ids: dict[str, int],
    database: Engine,
    method: str,
    path: str,
    body: dict[str, Any] | None,
) -> None:
    before = snapshot(database)

    response = seller.request(method, path.format(seller=ids["seller"]), json=body)

    assert response.status_code == 403
    assert response.json()["code"] == "admin_only"
    assert snapshot(database) == before


@pytest.mark.parametrize("target", ["seller", "admin"])
def test_a_seller_gets_403_even_with_a_bad_body_or_another_id(
    seller: TestClient, ids: dict[str, int], target: str
) -> None:
    assert seller.patch(f"/api/accounts/{ids[target]}", json={}).status_code == 403
    assert seller.patch("/api/accounts/999", json={"x": 1}).status_code == 403
    assert seller.post("/api/accounts", json={}).status_code == 403
    assert seller.patch("/api/settings", json={"nio_per_usd": "nope"}).status_code == 403


def test_the_admin_routes_are_the_ones_design_md_lists() -> None:
    paths = app.openapi()["paths"]
    assert set(paths["/api/accounts"]) == {"get", "post"}
    assert set(paths["/api/accounts/{account_id}"]) == {"patch"}
    assert set(paths["/api/settings"]) == {"get", "patch"}


# Accounts


def test_the_admin_sees_every_account_without_its_money(
    admin: TestClient, ids: dict[str, int]
) -> None:
    response = admin.get("/api/accounts")

    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {"id": ids["seller"], "username": "Ana", "is_admin": False, "disabled": False},
            {"id": ids["admin"], "username": "Gabriel", "is_admin": True, "disabled": False},
        ]
    }


def test_the_admin_creates_a_seller_who_can_log_in(admin: TestClient) -> None:
    response = admin.post("/api/accounts", json={"username": " Luis ", "password": NEW_PASSWORD})

    assert response.status_code == 201
    assert response.json() | {"id": 0} == {
        "id": 0,
        "username": "Luis",
        "is_admin": False,
        "disabled": False,
    }
    luis = browser("luis", NEW_PASSWORD).get("/api/me").json()
    assert luis == {"username": "Luis", "is_admin": False, "money_usd": "100.00"}


def test_a_taken_name_is_refused_whatever_its_capitals(admin: TestClient) -> None:
    response = admin.post("/api/accounts", json={"username": "ANA", "password": NEW_PASSWORD})

    assert response.status_code == 409
    assert response.json()["code"] == "username_taken"


@pytest.mark.parametrize(
    ("username", "password", "code"),
    [
        ("ana maría", NEW_PASSWORD, "username_looks_wrong"),
        ("", NEW_PASSWORD, "username_looks_wrong"),
        ("luis", "short", "password_too_short"),
    ],
)
def test_a_bad_new_account_is_refused(
    admin: TestClient, database: Engine, username: str, password: str, code: str
) -> None:
    before = snapshot(database)

    response = admin.post("/api/accounts", json={"username": username, "password": password})

    assert response.status_code == 422
    assert response.json()["code"] == code
    assert snapshot(database) == before


def test_a_reset_password_ends_the_sessions_and_replaces_the_old_one(
    admin: TestClient, seller: TestClient, ids: dict[str, int]
) -> None:
    response = admin.patch(f"/api/accounts/{ids['seller']}", json={"password": NEW_PASSWORD})

    assert response.status_code == 200
    assert seller.get("/api/me").status_code == 401
    assert not can_log_in("ana", PASSWORD)
    assert can_log_in("ana", NEW_PASSWORD)


def test_a_reset_password_lifts_a_lockout(
    admin: TestClient, ids: dict[str, int], database: Engine
) -> None:
    with Session(database) as session:
        session.execute(
            update(Account)
            .where(Account.id == ids["seller"])
            .values(locked_until=NOW + timedelta(minutes=15), failed_logins=3)
        )
        session.commit()
    assert not can_log_in("ana", PASSWORD)

    admin.patch(f"/api/accounts/{ids['seller']}", json={"password": NEW_PASSWORD})

    assert can_log_in("ana", NEW_PASSWORD)


def test_disabling_an_account_ends_its_session_at_once(
    admin: TestClient, seller: TestClient, ids: dict[str, int]
) -> None:
    assert seller.get("/api/me").status_code == 200

    response = admin.patch(f"/api/accounts/{ids['seller']}", json={"disabled": True})

    assert response.status_code == 200
    assert response.json()["disabled"] is True
    assert seller.get("/api/me").status_code == 401
    assert seller.get("/api/finds").status_code == 401
    assert not can_log_in("ana", PASSWORD)


def test_enabling_an_account_lets_it_log_in_again_but_brings_back_no_session(
    admin: TestClient, seller: TestClient, ids: dict[str, int]
) -> None:
    admin.patch(f"/api/accounts/{ids['seller']}", json={"disabled": True})

    response = admin.patch(f"/api/accounts/{ids['seller']}", json={"disabled": False})

    assert response.json()["disabled"] is False
    assert seller.get("/api/me").status_code == 401
    assert can_log_in("ana", PASSWORD)


def test_disabling_touches_only_that_account(
    admin: TestClient, seller: TestClient, ids: dict[str, int], database: Engine
) -> None:
    create_account(database, "Luis", PASSWORD, NOW)
    luis = browser("luis")

    admin.patch(f"/api/accounts/{ids['seller']}", json={"disabled": True})

    assert luis.get("/api/me").status_code == 200
    assert admin.get("/api/me").status_code == 200


@pytest.mark.parametrize("body", [{"disabled": True}, {"password": NEW_PASSWORD}])
def test_the_admin_cannot_change_their_own_account_here(
    admin: TestClient, ids: dict[str, int], database: Engine, body: dict[str, Any]
) -> None:
    before = snapshot(database)

    response = admin.patch(f"/api/accounts/{ids['admin']}", json=body)

    assert response.status_code == 422
    assert response.json()["code"] == "not_yourself"
    assert snapshot(database) == before
    assert admin.get("/api/me").status_code == 200


def test_an_unknown_account_is_404(admin: TestClient) -> None:
    response = admin.patch("/api/accounts/999", json={"disabled": True})

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({}, "nothing_to_change"),
        ({"password": "short"}, "password_too_short"),
    ],
)
def test_a_bad_change_is_refused_and_saves_nothing(
    admin: TestClient, ids: dict[str, int], database: Engine, body: dict[str, Any], code: str
) -> None:
    before = snapshot(database)

    response = admin.patch(f"/api/accounts/{ids['seller']}", json=body)

    assert response.status_code == 422
    assert response.json()["code"] == code
    assert snapshot(database) == before


# Shared settings

DEFAULTS = {
    "shipping_per_lb_usd": "7.00",
    "phone_shipping_usd": "35.00",
    "profit_percent": "25.00",
    "min_profit_usd": "15.00",
    "under_cheapest_percent": "8.00",
    "sale_cost_usd": "3.00",
    "nio_per_usd": "36.6243",
}


def test_every_seller_reads_the_settings(seller: TestClient) -> None:
    response = seller.get("/api/settings")

    assert response.status_code == 200
    assert response.json() == DEFAULTS


def test_the_migration_starts_with_the_numbers_of_requirements_md(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = f"sqlite:///{tmp_path / 'migrated.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "alembic"))
    command.upgrade(config, "head")

    migrated = create_engine(url)
    with Session(migrated) as session:
        assert settings.load(session) == DEFAULT_SETTINGS
        assert session.scalar(select(func.count()).select_from(RuleSettings)) == 1
    migrated.dispose()


def test_the_admin_changes_some_settings_and_keeps_the_rest(admin: TestClient) -> None:
    response = admin.patch("/api/settings", json={"profit_percent": "30", "nio_per_usd": "36.7"})

    assert response.status_code == 200
    assert response.json() == DEFAULTS | {"profit_percent": "30.00", "nio_per_usd": "36.7000"}
    assert admin.get("/api/settings").json() == response.json()


def test_new_settings_change_comprar_for_every_seller(
    admin: TestClient, seller: TestClient, ids: dict[str, int], database: Engine
) -> None:
    set_money(database, ids["seller"], Decimal("1000"))
    add_find(database)  # the first example: $99, max $119.82, shipping $8.40
    assert seller.get("/api/finds").json()["items"][0]["shipping_usd"] == "8.40"

    admin.patch("/api/settings", json={"shipping_per_lb_usd": "8.00"})
    assert seller.get("/api/finds").json()["items"][0]["shipping_usd"] == "9.60"

    admin.patch("/api/settings", json={"min_profit_usd": "60"})  # max now $90.68
    assert seller.get("/api/finds").json()["items"] == []


@pytest.mark.parametrize(
    "body",
    [
        {"shipping_per_lb_usd": "-1"},
        {"shipping_per_lb_usd": "7.001"},
        {"shipping_per_lb_usd": "101"},
        {"profit_percent": "25.001"},
        {"under_cheapest_percent": "100"},
        {"nio_per_usd": "0"},
        {"nio_per_usd": "36,62"},
        {"sale_cost_usd": "NaN"},
        {"sale_cost_usd": ""},
        {"phone_shipping_usd": "30", "nio_per_usd": "0"},
    ],
)
def test_a_setting_that_looks_wrong_is_refused_and_saves_nothing(
    admin: TestClient, body: dict[str, str]
) -> None:
    response = admin.patch("/api/settings", json=body)

    assert response.status_code == 422
    assert response.json()["code"] == "setting_looks_wrong"
    assert admin.get("/api/settings").json() == DEFAULTS


def test_settings_with_nothing_in_them_are_refused(admin: TestClient) -> None:
    response = admin.patch("/api/settings", json={})

    assert response.status_code == 422
    assert response.json()["code"] == "nothing_to_change"
