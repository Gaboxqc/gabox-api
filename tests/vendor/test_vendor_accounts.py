"""Accounts and sessions (task 15), against the test database. Passwords are made fresh for each
run: the repo is public."""

import os
import re
import secrets
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from api.core.config import settings
from api.vendor import accounts
from api.vendor.accounts import AccountError, create_account
from api.vendor.app import app
from api.vendor.models import Account, Base, LoginSession
from api.vendor.routes import get_clock, get_engine
from api.vendor.routes.login import COOKIE

NOW = datetime(2026, 12, 17, 18, tzinfo=UTC)
PASSWORD = secrets.token_urlsafe(12)
OPEN = {"/api/login", "/api/health"}
# The search engine's endpoints check their own secret instead (test_vendor_search.py).
ENGINE = "/api/engine/"


def at(when: datetime) -> None:
    app.dependency_overrides[get_clock] = lambda: lambda: when


@pytest.fixture
def client(database: Engine) -> Iterator[TestClient]:
    """A browser with no session yet. HTTPS, because the session cookie is Secure."""
    app.dependency_overrides[get_engine] = lambda: database
    at(NOW)
    create_account(database, "Ana", PASSWORD, NOW)
    yield TestClient(app, base_url="https://testserver")
    app.dependency_overrides.clear()


def log_in(client: TestClient, username: str = "ana", password: str = PASSWORD) -> int:
    response = client.post("/api/login", json={"username": username, "password": password})
    return int(response.status_code)


def private_routes() -> list[tuple[str, str]]:
    """Every endpoint under /api, read from the API's own schema so a new one cannot be missed."""
    return sorted(
        (method.upper(), path)
        for path, methods in app.openapi()["paths"].items()
        if path.startswith("/api/") and path not in OPEN and not path.startswith(ENGINE)
        for method in methods
    )


def test_there_are_private_routes_to_check() -> None:
    assert {
        ("GET", "/api/finds"),
        ("GET", "/api/sources"),
        ("GET", "/api/me"),
        ("POST", "/api/logout"),
    } <= set(private_routes())


@pytest.mark.parametrize(("method", "path"), private_routes())
@pytest.mark.parametrize("cookie", [None, "made-up-token"])
def test_every_endpoint_but_login_and_the_trigger_needs_a_session(
    client: TestClient, method: str, path: str, cookie: str | None
) -> None:
    if cookie:
        client.cookies.set(COOKIE, cookie)

    response = client.request(method, re.sub(r"\{\w+\}", "1", path))

    assert response.status_code == 401
    assert response.json()["code"] == "not_logged_in"


def test_login_gives_a_cookie_scripts_cannot_read(client: TestClient) -> None:
    response = client.post("/api/login", json={"username": "ana", "password": PASSWORD})

    assert response.status_code == 200
    assert response.json() == {"username": "Ana", "is_admin": False, "money_usd": "100.00"}
    cookie = response.headers["set-cookie"].lower()
    for part in ("httponly", "secure", "samesite=lax", "path=/", f"max-age={30 * 24 * 3600}"):
        assert part in cookie
    assert client.get("/api/me").json()["username"] == "Ana"


def test_the_database_keeps_only_a_hash_of_the_token(client: TestClient, database: Engine) -> None:
    log_in(client)
    token = client.cookies[COOKIE]

    with Session(database) as session:
        stored = session.scalars(select(LoginSession.token_hash)).one()
    assert stored != token
    assert stored == accounts.token_hash(token)


def test_usernames_ignore_case_and_spaces(client: TestClient) -> None:
    assert log_in(client, " ANA ") == 200
    assert log_in(client, "ana") == 200


def test_a_username_is_shown_as_it_was_typed(client: TestClient) -> None:
    log_in(client, "aNA")

    assert client.get("/api/me").json()["username"] == "Ana"


def test_the_database_refuses_two_names_that_differ_only_in_capitals(database: Engine) -> None:
    create_account(database, "luis", PASSWORD, NOW)

    with Session(database) as session:
        session.add(
            Account(
                username="LUIS",
                password_hash=accounts.hash_password(PASSWORD),
                is_admin=False,
                disabled=False,
                failed_logins=0,
                created=NOW,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_a_wrong_user_and_a_wrong_password_look_the_same(client: TestClient) -> None:
    wrong_password = client.post("/api/login", json={"username": "ana", "password": "x" * 12})
    wrong_user = client.post("/api/login", json={"username": "nobody", "password": PASSWORD})

    assert wrong_password.status_code == wrong_user.status_code == 401
    assert wrong_password.json() == wrong_user.json()
    assert "set-cookie" not in wrong_password.headers


def test_a_disabled_account_cannot_log_in(client: TestClient, database: Engine) -> None:
    with Session(database) as session:
        session.execute(update(Account).values(disabled=True))
        session.commit()

    assert log_in(client) == 401


def test_disabling_an_account_ends_its_session_at_once(
    client: TestClient, database: Engine
) -> None:
    log_in(client)
    assert client.get("/api/me").status_code == 200
    with Session(database) as session:
        session.execute(update(Account).values(disabled=True))
        session.commit()

    assert client.get("/api/me").status_code == 401


def test_a_session_lasts_30_days(client: TestClient) -> None:
    log_in(client)

    at(NOW + timedelta(days=30) - timedelta(seconds=1))
    assert client.get("/api/me").status_code == 200
    at(NOW + timedelta(days=30))
    assert client.get("/api/me").status_code == 401


def test_logout_ends_the_session_even_if_the_cookie_comes_back(
    client: TestClient, database: Engine
) -> None:
    log_in(client)
    token = client.cookies[COOKIE]

    assert client.post("/api/logout").status_code == 204

    client.cookies.set(COOKIE, token)
    assert client.get("/api/me").status_code == 401
    with Session(database) as session:
        assert session.scalar(select(func.count()).select_from(LoginSession)) == 0


def test_logging_in_clears_expired_sessions(client: TestClient, database: Engine) -> None:
    log_in(client)
    at(NOW + timedelta(days=31))

    log_in(client)

    with Session(database) as session:
        assert session.scalar(select(func.count()).select_from(LoginSession)) == 1


def test_a_change_from_another_site_is_refused(client: TestClient) -> None:
    response = client.post(
        "/api/login",
        json={"username": "ana", "password": PASSWORD},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "wrong_origin"


def test_a_change_from_our_own_page_is_accepted(client: TestClient) -> None:
    response = client.post(
        "/api/login",
        json={"username": "ana", "password": PASSWORD},
        headers={"Origin": "https://testserver"},
    )

    assert response.status_code == 200


# Behind the personal site (decision 020)

SITE = "https://gabrielmayorga.dev"


@pytest.fixture
def behind_site(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "vendor_public_url", f"{SITE}/vendor/")


def test_behind_the_site_the_cookie_stays_under_vendor(
    client: TestClient, behind_site: None
) -> None:
    response = client.post("/api/login", json={"username": "ana", "password": PASSWORD})

    assert "path=/vendor;" in response.headers["set-cookie"].lower()


def test_behind_the_site_a_login_from_its_pages_is_accepted(
    client: TestClient, behind_site: None
) -> None:
    response = client.post(
        "/api/login", json={"username": "ana", "password": PASSWORD}, headers={"Origin": SITE}
    )

    assert response.status_code == 200


@pytest.mark.parametrize(
    "origin", ["https://evil.example", "http://gabrielmayorga.dev", "https://x.gabrielmayorga.dev"]
)
def test_behind_the_site_other_sites_are_still_refused(
    client: TestClient, behind_site: None, origin: str
) -> None:
    response = client.post(
        "/api/login", json={"username": "ana", "password": PASSWORD}, headers={"Origin": origin}
    )

    assert response.status_code == 403


def test_logout_clears_the_cookie_on_the_same_path(client: TestClient, behind_site: None) -> None:
    log_in(client)
    response = client.post("/api/logout", headers={"Cookie": f"{COOKIE}={client.cookies[COOKIE]}"})

    assert response.status_code == 204
    assert "path=/vendor;" in response.headers["set-cookie"].lower()


def test_every_answer_has_the_security_headers(client: TestClient) -> None:
    for response in (client.get("/api/health"), client.get("/api/me")):
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "same-origin"


# Lockout (task 16)

WRONG = "x" * 12


def fail(client: TestClient, times: int, username: str = "ana") -> None:
    for _ in range(times):
        assert log_in(client, username, WRONG) == 401


def test_nine_wrong_passwords_do_not_lock_the_account(client: TestClient) -> None:
    fail(client, 9)

    assert log_in(client) == 200


def test_the_tenth_wrong_password_locks_the_account_for_15_minutes(client: TestClient) -> None:
    fail(client, 10)

    at(NOW + timedelta(minutes=15) - timedelta(seconds=1))
    assert log_in(client) == 401
    at(NOW + timedelta(minutes=15))
    assert log_in(client) == 200


def test_tries_during_a_lock_do_not_make_it_longer(client: TestClient) -> None:
    fail(client, 10)
    at(NOW + timedelta(minutes=14))
    fail(client, 10)

    at(NOW + timedelta(minutes=15))
    assert log_in(client) == 200


def test_wrong_passwords_older_than_15_minutes_do_not_count(client: TestClient) -> None:
    fail(client, 9)
    at(NOW + timedelta(minutes=15))
    fail(client, 9)

    assert log_in(client) == 200


def test_a_right_password_starts_the_count_again(client: TestClient) -> None:
    fail(client, 9)
    assert log_in(client) == 200
    fail(client, 9)

    assert log_in(client) == 200


def test_after_a_lock_ends_the_count_starts_again(client: TestClient) -> None:
    fail(client, 10)
    at(NOW + timedelta(minutes=15))
    fail(client, 9)

    assert log_in(client) == 200


def test_a_lock_touches_only_its_own_account(client: TestClient, database: Engine) -> None:
    create_account(database, "luis", PASSWORD, NOW)
    fail(client, 10)

    assert log_in(client, "luis") == 200


def test_a_locked_account_looks_like_a_wrong_password(client: TestClient) -> None:
    fail(client, 10)

    locked = client.post("/api/login", json={"username": "ana", "password": PASSWORD})
    wrong_password = client.post("/api/login", json={"username": "ana", "password": WRONG})
    wrong_user = client.post("/api/login", json={"username": "nobody", "password": PASSWORD})

    assert locked.status_code == wrong_password.status_code == wrong_user.status_code == 401
    assert locked.json() == wrong_password.json() == wrong_user.json()
    assert "set-cookie" not in locked.headers


@pytest.mark.skipif(
    not os.environ.get("VENDOR_TEST_POSTGRES_URL"),
    reason="needs PostgreSQL's row locks; set VENDOR_TEST_POSTGRES_URL to an empty database",
)
def test_guesses_sent_together_are_all_counted() -> None:
    database = create_engine(os.environ["VENDOR_TEST_POSTGRES_URL"])
    Base.metadata.drop_all(database)
    Base.metadata.create_all(database)
    create_account(database, "ana", PASSWORD, NOW)

    with ThreadPoolExecutor(max_workers=5) as pool:
        tries = list(pool.map(lambda _: accounts.log_in(database, "ana", WRONG, NOW), range(10)))

    assert tries == [None] * 10
    assert accounts.log_in(database, "ana", PASSWORD, NOW) is None
    Base.metadata.drop_all(database)
    database.dispose()


# Creating accounts


# PATCH /api/me: money and password (task 17)


def test_a_new_account_starts_with_100_dollars(database: Engine) -> None:
    account_id = create_account(database, "luis", PASSWORD, NOW)

    with Session(database) as session:
        assert session.get_one(Account, account_id).money_usd == Decimal("100.00")


def test_a_seller_changes_their_money(client: TestClient) -> None:
    log_in(client)

    response = client.patch("/api/me", json={"money_usd": "50"})

    assert response.status_code == 200
    assert response.json()["money_usd"] == "50.00"
    assert client.get("/api/me").json()["money_usd"] == "50.00"


@pytest.mark.parametrize(
    "money", ["-1", "abc", "1.234", "100000", "", "NaN", "1e3", " 50", "\uff15\uff10"]
)
def test_money_that_looks_wrong_is_refused(client: TestClient, money: str) -> None:
    log_in(client)

    response = client.patch("/api/me", json={"money_usd": money})

    assert response.status_code == 422
    assert response.json()["code"] == "money_looks_wrong"
    assert client.get("/api/me").json()["money_usd"] == "100.00"


def test_zero_and_the_most_are_allowed(client: TestClient) -> None:
    log_in(client)

    for money in ("0", "99999.99"):
        assert client.patch("/api/me", json={"money_usd": money}).status_code == 200


def test_a_change_with_nothing_in_it_is_refused(client: TestClient) -> None:
    log_in(client)

    response = client.patch("/api/me", json={})

    assert response.status_code == 422
    assert response.json()["code"] == "nothing_to_change"


def test_the_account_changed_is_always_the_sessions(client: TestClient, database: Engine) -> None:
    create_account(database, "bob", PASSWORD, NOW)
    log_in(client)

    client.patch("/api/me", json={"username": "bob", "id": 2, "money_usd": "1.00"})

    with Session(database) as session:
        rows = session.execute(select(Account.username, Account.money_usd)).all()
    money = {name: amount for name, amount in rows}
    assert money == {"Ana": Decimal("1.00"), "bob": Decimal("100.00")}


def test_a_seller_changes_their_password(client: TestClient) -> None:
    log_in(client)
    new = secrets.token_urlsafe(12)

    response = client.patch("/api/me", json={"current_password": PASSWORD, "new_password": new})

    assert response.status_code == 200
    assert client.get("/api/me").status_code == 200  # this browser stays in
    assert log_in(client, password=PASSWORD) == 401
    assert log_in(client, password=new) == 200


def test_a_new_password_ends_the_other_sessions(client: TestClient) -> None:
    phone = TestClient(app, base_url="https://testserver")
    assert log_in(phone) == 200
    log_in(client)

    client.patch(
        "/api/me", json={"current_password": PASSWORD, "new_password": secrets.token_urlsafe(12)}
    )

    assert phone.get("/api/me").status_code == 401
    assert client.get("/api/me").status_code == 200


@pytest.mark.parametrize("current", [None, "", "wrong-password"])
def test_a_new_password_needs_the_current_one(client: TestClient, current: str | None) -> None:
    log_in(client)

    response = client.patch(
        "/api/me",
        json={
            "current_password": current,
            "new_password": secrets.token_urlsafe(12),
            "money_usd": "1.00",
        },
    )

    assert response.status_code == 403
    assert response.json()["code"] == "wrong_password"
    assert client.get("/api/me").json()["money_usd"] == "100.00"  # nothing changed
    assert log_in(client) == 200


def test_a_short_new_password_is_refused(client: TestClient) -> None:
    log_in(client)

    response = client.patch("/api/me", json={"current_password": PASSWORD, "new_password": "short"})

    assert response.status_code == 422
    assert response.json()["code"] == "password_too_short"
    assert log_in(client) == 200


def test_a_username_can_be_used_only_once(database: Engine) -> None:
    create_account(database, "luis", PASSWORD, NOW)

    with pytest.raises(AccountError, match="already"):
        create_account(database, "LUIS", PASSWORD, NOW)


@pytest.mark.parametrize("username", ["", "two words", "x" * 51])
def test_a_bad_username_is_refused(database: Engine, username: str) -> None:
    with pytest.raises(AccountError, match="username"):
        create_account(database, username, PASSWORD, NOW)


def test_a_short_password_is_refused(database: Engine) -> None:
    with pytest.raises(AccountError, match="at least 8"):
        create_account(database, "luis", "1234567", NOW)


def test_passwords_are_stored_with_argon2(database: Engine) -> None:
    create_account(database, "luis", PASSWORD, NOW)

    with Session(database) as session:
        stored = session.scalars(select(Account.password_hash)).one()
    assert stored.startswith("$argon2id$")
    assert PASSWORD not in stored
