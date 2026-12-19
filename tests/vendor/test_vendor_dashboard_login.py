"""Gabriel's portfolio dashboard login counts as Vendor's admin, as it does in StatPitch."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session, SQLModel, select

from api.core.auth.models import AdminSession, AdminUser
from api.core.auth.passwords import hash_password
from api.core.auth.sessions import create_session, revoke_session
from api.core.config import settings
from api.vendor.accounts import create_account, list_accounts
from api.vendor.app import app
from tests.vendor.common import NOW, PASSWORD


@pytest.fixture
def dashboard(database: Engine, ids: dict[str, int]) -> Iterator[tuple[Engine, str]]:
    """The dashboard's tables beside Vendor's, and a live dashboard session for `gabox`."""
    SQLModel.metadata.create_all(
        database, tables=[AdminUser.__table__, AdminSession.__table__]  # type: ignore[list-item]
    )
    with Session(database) as db:
        user = AdminUser(username="gabox", password_hash=hash_password(PASSWORD + "-dash"))
        db.add(user)
        db.commit()
        db.refresh(user)
        _, token = create_session(db, user, ip_address=None, user_agent=None)
    yield database, token


def browser_with(token: str) -> TestClient:
    client = TestClient(app, base_url="https://testserver")
    client.cookies.set(settings.session_cookie_name, token)
    return client


def test_the_dashboard_login_opens_vendor_as_admin(dashboard: tuple[Engine, str]) -> None:
    database, token = dashboard
    client = browser_with(token)
    answer = client.get("/api/me")
    assert answer.status_code == 200
    assert answer.json()["username"] == "gabox"
    assert answer.json()["is_admin"] is True
    assert client.get("/api/accounts").status_code == 200
    # Made once, then reused.
    client.get("/api/me")
    assert [a.username for a in list_accounts(database) if a.is_admin] == ["gabox"]


def test_an_existing_vendor_admin_is_reused(dashboard: tuple[Engine, str]) -> None:
    database, token = dashboard
    own_id = create_account(database, "Gabox", PASSWORD, NOW, is_admin=True)
    assert browser_with(token).get("/api/me").json()["username"] == "Gabox"
    assert [a.id for a in list_accounts(database) if a.is_admin] == [own_id]


def test_a_seller_with_the_same_name_does_not_become_admin(
    dashboard: tuple[Engine, str],
) -> None:
    database, token = dashboard
    create_account(database, "gabox", PASSWORD, NOW)
    assert browser_with(token).get("/api/me").status_code == 401


def test_a_closed_dashboard_session_does_not_count(dashboard: tuple[Engine, str]) -> None:
    database, token = dashboard
    with Session(database) as db:
        session = db.exec(select(AdminSession)).one()
        revoke_session(db, session)
    assert browser_with(token).get("/api/me").status_code == 401
    assert browser_with("not-a-token").get("/api/me").status_code == 401


def test_a_vendor_login_still_wins(dashboard: tuple[Engine, str]) -> None:
    _, token = dashboard
    client = TestClient(app, base_url="https://testserver")
    assert (
        client.post("/api/login", json={"username": "ana", "password": PASSWORD}).status_code == 200
    )
    client.cookies.set(settings.session_cookie_name, token)
    assert client.get("/api/me").json()["username"] == "ana"


def test_the_dashboard_admin_can_change_their_money(dashboard: tuple[Engine, str]) -> None:
    _, token = dashboard
    client = browser_with(token)
    answer = client.patch(
        "/api/me", json={"money_usd": "500"}, headers={"Origin": "https://testserver"}
    )
    assert answer.status_code == 200
    assert answer.json()["money_usd"] == "500.00"
    assert client.get("/api/me").json()["money_usd"] == "500.00"
