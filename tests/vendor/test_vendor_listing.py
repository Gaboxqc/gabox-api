"""The listing (task 25), against the test PostgreSQL: a Spanish text for Marketplace with the
seller's own selling price. Vendor never posts it."""

from datetime import timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete
from sqlalchemy.orm import Session

from api.vendor.app import app
from api.vendor.models import Deal
from api.vendor.routes.products import listing_text
from tests.vendor.common import NOW
from tests.vendor.test_vendor_api import add_find
from tests.vendor.test_vendor_purchases import buy, sell


def listing(client: TestClient, product_id: int) -> str:
    response = client.get(f"/api/products/{product_id}/listing")
    assert response.status_code == 200, response.text
    assert response.json()["product_id"] == product_id
    text: str = response.json()["text"]
    return text


# The check in tasks.md: the pasted text needs no fixes


def test_the_text_has_name_condition_and_the_price_comprar_shows(
    ana: TestClient, database: Engine
) -> None:
    product_id = add_find(database)  # Siman C$6,500, so C$5,980 on Comprar

    assert listing(ana, product_id) == "JBL Charge 6\nNuevo, sellado.\nPrecio: C$5,980"


def test_the_price_is_rounded_down_to_whole_cordobas() -> None:
    assert listing_text("X", Decimal("5979.99")) == "X\nNuevo, sellado.\nPrecio: C$5,979"
    assert listing_text("X", Decimal("1234567.5")) == "X\nNuevo, sellado.\nPrecio: C$1,234,567"
    assert listing_text("X", Decimal("850")) == "X\nNuevo, sellado.\nPrecio: C$850"
    # Comprar rounds to the cent first, so a price a hair under a whole córdoba shows as it.
    assert listing_text("X", Decimal("5979.996")) == "X\nNuevo, sellado.\nPrecio: C$5,980"


# Whose price


def test_a_sellers_own_sale_is_their_price_and_nobody_elses(
    ana: TestClient, luis: TestClient, database: Engine
) -> None:
    product_id = add_find(database)

    sell(ana, buy(ana, product_id)["purchase_id"], "7000.00")

    assert listing(ana, product_id).endswith("Precio: C$7,000")
    assert listing(luis, product_id).endswith("Precio: C$5,980")


def test_it_works_after_the_deal_is_gone(ana: TestClient, database: Engine) -> None:
    product_id = add_find(database)
    with Session(database) as session:
        session.execute(delete(Deal).where(Deal.product_id == product_id))
        session.commit()

    assert listing(ana, product_id).endswith("Precio: C$5,980")


# No text


def test_a_product_with_no_price_that_counts_has_no_listing(
    ana: TestClient, database: Engine
) -> None:
    no_price = add_find(database, name="Sony XM6", local=None)
    old_price = add_find(database, name="Anker 737", seen=NOW - timedelta(days=31))

    for product_id in (no_price, old_price):
        response = ana.get(f"/api/products/{product_id}/listing")
        assert response.status_code == 404
        assert response.json()["code"] == "no_price"


def test_a_missing_product_is_404(ana: TestClient) -> None:
    response = ana.get("/api/products/999999/listing")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_it_needs_a_session(ana: TestClient, database: Engine) -> None:
    product_id = add_find(database)
    stranger = TestClient(app, base_url="https://testserver")

    assert stranger.get(f"/api/products/{product_id}/listing").status_code == 401
