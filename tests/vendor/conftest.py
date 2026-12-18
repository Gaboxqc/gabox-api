"""Vendor's test database: a fresh in-memory SQLite per test, built from Vendor's tables, with
the settings row the migration adds. Vendor's app is tested on its own, at the paths the screens
call (`/api/...`); `test_vendor_mount.py` checks it is reachable under /vendor."""

from collections.abc import Iterator
from dataclasses import asdict
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from api.vendor.accounts import create_account, set_money
from api.vendor.app import app
from api.vendor.models import Base, RuleSettings
from api.vendor.routes import get_clock, get_engine
from api.vendor.rule import DEFAULT_SETTINGS
from tests.vendor.common import NOW, PASSWORD, browser


@pytest.fixture
def database() -> Iterator[Engine]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _):  # type: ignore[no-untyped-def]
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(RuleSettings(id=1, **asdict(DEFAULT_SETTINGS)))
        session.commit()
    yield engine
    app.dependency_overrides.clear()
    engine.dispose()


@pytest.fixture
def ids(database: Engine) -> Iterator[dict[str, int]]:
    app.dependency_overrides[get_engine] = lambda: database
    app.dependency_overrides[get_clock] = lambda: lambda: NOW
    found = {}
    for name in ("ana", "luis"):
        found[name] = create_account(database, name, PASSWORD, NOW)
        set_money(database, found[name], Decimal("1000"))
    yield found
    app.dependency_overrides.clear()


@pytest.fixture
def ana(ids: dict[str, int]) -> TestClient:
    return browser("ana")


@pytest.fixture
def luis(ids: dict[str, int]) -> TestClient:
    return browser("luis")
