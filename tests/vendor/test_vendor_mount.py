"""Vendor is reachable under /vendor on the Gabox API, with its own error shape, and its health
check says whether the database answers."""

from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine
from sqlalchemy.pool import StaticPool

from api.vendor.app import app as vendor_app
from api.vendor.routes import get_engine
from main import app


def test_vendor_answers_under_vendor_api(database: Engine) -> None:
    vendor_app.dependency_overrides[get_engine] = lambda: database
    client = TestClient(app, base_url="https://testserver")

    assert client.get("/vendor/api/health").json() == {"status": "ok", "database": "ok"}
    refused = client.get("/vendor/api/finds")
    assert refused.status_code == 401
    assert refused.json() == {"code": "not_logged_in", "message": "Log in first."}


def test_health_says_when_the_database_is_down() -> None:
    broken = create_engine(
        "postgresql://nobody:nothing@127.0.0.1:1/none",
        poolclass=StaticPool,
        connect_args={"connect_timeout": 1},
    )
    vendor_app.dependency_overrides[get_engine] = lambda: broken
    try:
        response = TestClient(vendor_app).get("/api/health")
    finally:
        vendor_app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "down"}


def test_a_change_from_another_site_is_refused(database: Engine) -> None:
    vendor_app.dependency_overrides[get_engine] = lambda: database
    client = TestClient(vendor_app, base_url="https://testserver")

    response = client.post(
        "/api/login",
        json={"username": "a", "password": "b"},
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "wrong_origin"


def test_answers_are_never_cached(database: Engine) -> None:
    vendor_app.dependency_overrides[get_engine] = lambda: database

    response = TestClient(vendor_app).get("/api/health")

    assert response.headers["cache-control"] == "no-store"
