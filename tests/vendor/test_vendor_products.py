"""Fixing mistakes (task 21): correct a weight, reject a match. Against the test PostgreSQL; the
search reads saved pages, never the real sites."""

from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from api.vendor.app import app
from api.vendor.models import Match, Product, ShopItem
from tests.vendor.test_vendor_api import add_find, finds
from tests.vendor.test_vendor_prices import checks
from tests.vendor.test_vendor_search import MORNING, SIMAN_S26, at, readers, run_search


def matches(engine: Engine) -> dict[str, bool]:
    """Each match as "shop title": rejected."""
    with Session(engine) as session:
        return {
            title: rejected
            for title, rejected in session.execute(
                select(ShopItem.title, Match.rejected).join(
                    Match, Match.shop_item_id == ShopItem.id
                )
            )
        }


def s26_rejected(engine: Engine) -> bool:
    """Whether the match of the Galaxy S26 Ultra with Siman's phone is rejected."""
    [rejected] = [r for title, r in matches(engine).items() if title.startswith(SIMAN_S26)]
    return rejected


# The check in tasks.md


def test_a_rejected_match_is_still_rejected_after_the_next_search(
    ana: TestClient, luis: TestClient, database: Engine
) -> None:
    run_search(database, readers(), at(MORNING))
    with Session(database) as session:
        product_id, item_id = session.execute(
            select(Match.product_id, Match.shop_item_id)
            .join(ShopItem, ShopItem.id == Match.shop_item_id)
            .where(ShopItem.title.startswith(SIMAN_S26))
        ).one()
    assert s26_rejected(database) is False

    response = ana.post(f"/api/products/{product_id}/matches/{item_id}/reject")
    assert response.status_code == 200
    assert response.json() == {"product_id": product_id, "shop_item_id": item_id, "rejected": True}

    # The next search, hours later, reads the same pages and finds the same pair again.
    run_search(database, readers(), at(MORNING + timedelta(hours=8)))

    assert s26_rejected(database) is True
    for client in (ana, luis):
        for find in finds(client):
            assert item_id not in [p["shop_item_id"] for p in find["prices"]]


# Rejecting


def test_a_rejected_match_stops_counting_for_everyone(
    ana: TestClient, luis: TestClient, database: Engine
) -> None:
    product_id = add_find(database)
    [find] = finds(luis)
    item_id = find["prices"][0]["shop_item_id"]

    assert ana.post(f"/api/products/{product_id}/matches/{item_id}/reject").status_code == 200

    assert finds(luis) == []
    assert [c["product_id"] for c in checks(luis)] == [product_id]
    # Again changes nothing.
    assert ana.post(f"/api/products/{product_id}/matches/{item_id}/reject").status_code == 200


@pytest.mark.parametrize("wrong", ["product", "item"])
def test_an_unknown_match_is_404(ana: TestClient, database: Engine, wrong: str) -> None:
    product_id = add_find(database)
    other = add_find(database, "JBL Flip 7")
    path = (
        f"/api/products/{other}/matches/1/reject"
        if wrong == "product"
        else f"/api/products/{product_id}/matches/999/reject"
    )

    response = ana.post(path)

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
    assert set(matches(database).values()) == {False}


# Correcting a weight


def weight_of(engine: Engine, product_id: int) -> tuple[Any, Any]:
    with Session(engine) as session:
        product = session.get(Product, product_id)
        assert product is not None
        return product.weight_lb, product.weight_source


def test_a_corrected_weight_replaces_the_estimate_and_changes_the_answer_for_everyone(
    ana: TestClient, luis: TestClient, database: Engine
) -> None:
    product_id = add_find(database, weight=None, category="speaker")  # estimated at 2 lb
    assert finds(luis)[0]["shipping_usd"] == "14.00"

    response = ana.patch(f"/api/products/{product_id}", json={"weight_lb": "1.20"})

    assert response.status_code == 200
    assert response.json() == {
        "product_id": product_id,
        "weight_lb": "1.20",
        "weight_source": "seller",
    }
    [find] = finds(luis)
    assert (find["weight_lb"], find["weight_source"], find["shipping_usd"], find["max_usd"]) == (
        "1.20",
        "seller",
        "8.40",
        "119.82",
    )


def test_a_product_with_no_weight_can_get_one_and_then_needs_a_price(
    ana: TestClient, database: Engine
) -> None:
    product_id = add_find(database, "LG OLED TV", local=None, weight=None, category="tv")
    assert checks(ana)[0]["needed_nio"] is None

    assert ana.patch(f"/api/products/{product_id}", json={"weight_lb": "45"}).status_code == 200

    [check] = checks(ana)
    assert (check["weight_lb"], check["shipping_usd"]) == ("45.00", "315.00")
    assert check["needed_nio"] is not None


def test_the_next_search_keeps_a_corrected_weight(ana: TestClient, database: Engine) -> None:
    run_search(database, readers(), at(MORNING))
    with Session(database) as session:
        product_id = session.scalars(select(Product.id).order_by(Product.id)).first()
    assert product_id is not None

    ana.patch(f"/api/products/{product_id}", json={"weight_lb": "3.30"})
    run_search(database, readers(), at(MORNING + timedelta(hours=8)))

    assert weight_of(database, product_id) == (Decimal("3.30"), "seller")


@pytest.mark.parametrize("weight", ["0", "0.00", "-1", "1,2", "abc", "", "200.01", "1.234", "1000"])
def test_a_weight_that_looks_wrong_is_refused(
    ana: TestClient, database: Engine, weight: str
) -> None:
    product_id = add_find(database)

    response = ana.patch(f"/api/products/{product_id}", json={"weight_lb": weight})

    assert response.status_code == 422
    assert response.json()["code"] == "weight_looks_wrong"
    assert weight_of(database, product_id)[0] == Decimal("1.20")


def test_an_unknown_product_is_404(ana: TestClient, database: Engine) -> None:
    response = ana.patch("/api/products/999", json={"weight_lb": "1.00"})

    assert response.status_code == 404


def test_nobody_without_a_session_can_fix_anything(database: Engine, ids: dict[str, int]) -> None:
    product_id = add_find(database)
    client = TestClient(app, base_url="https://testserver")

    assert client.patch(f"/api/products/{product_id}", json={"weight_lb": "9"}).status_code == 401
    assert client.post(f"/api/products/{product_id}/matches/1/reject").status_code == 401
    assert weight_of(database, product_id)[0] == Decimal("1.20")
    assert set(matches(database).values()) == {False}
