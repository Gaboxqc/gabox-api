"""What Vendor's tests share: a fixed clock and the two sellers' password."""

import secrets
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from api.vendor.app import app

NOW = datetime(2026, 12, 17, 18, tzinfo=UTC)  # noon in Managua

# Two sellers, "ana" and "luis", with $1,000 each. Passwords are made fresh for each run: the
# repo is public.
PASSWORD = secrets.token_urlsafe(12)


def browser(username: str) -> TestClient:
    """A browser logged in as `username`. HTTPS, because the session cookie is Secure."""
    client = TestClient(app, base_url="https://testserver")
    response = client.post("/api/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200
    return client
