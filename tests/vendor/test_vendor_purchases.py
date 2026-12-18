"""Purchases and sales (task 22), against the test PostgreSQL. Two sellers, "ana" and "luis"
(fixtures in conftest.py): neither can read, add to or delete the other's purchases and sales."""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from api.vendor import rule, settings
from api.vendor.app import app
from api.vendor.models import Purchase, Sale
from tests.vendor.test_vendor_api import add_find


def buy(
    client: TestClient, product_id: int, paid: str = "99.00", quantity: int = 1, **extra: Any
) -> Any:
    response = client.post(
        "/api/purchases",
        json={"product_id": product_id, "quantity": quantity, "paid_usd": paid, **extra},
    )
    assert response.status_code == 201, response.text
    return response.json()


def sell(client: TestClient, purchase_id: int, price: str = "5980.00", **extra: Any) -> Any:
    response = client.post(
        f"/api/purchases/{purchase_id}/sales", json={"price_nio": price, **extra}
    )
    assert response.status_code == 201, response.text
    return response.json()


def purchases(client: TestClient) -> list[dict[str, Any]]:
    response = client.get("/api/purchases")
    assert response.status_code == 200
    items: list[dict[str, Any]] = response.json()["items"]
    return items


def count(engine: Engine, table: type[Purchase] | type[Sale]) -> int:
    with Session(engine) as session:
        return session.scalar(select(func.count()).select_from(table)) or 0


# The check in tasks.md


def test_each_endpoint_answers_404_for_another_sellers_data(
    ana: TestClient, luis: TestClient, database: Engine
) -> None:
    product_id = add_find(database)
    purchase = buy(ana, product_id, quantity=2)
    sale_id = sell(ana, purchase["purchase_id"])["sales"][0]["sale_id"]
    others = f"/api/purchases/{purchase['purchase_id']}"

    assert purchases(luis) == []
    assert "ana" not in luis.get("/api/purchases").text.lower()
    for response in (
        luis.post(f"{others}/sales", json={"price_nio": "5000.00"}),
        luis.delete(f"/api/sales/{sale_id}"),
        luis.delete(others),
    ):
        assert response.status_code == 404
        assert response.json()["code"] == "not_found"

    # Nothing of Ana's changed.
    [mine] = purchases(ana)
    assert (mine["sold"], len(mine["sales"])) == (1, 1)
    assert (count(database, Purchase), count(database, Sale)) == (1, 1)


def test_a_purchase_or_sale_that_does_not_exist_is_404(
    ana: TestClient, ids: dict[str, int]
) -> None:
    assert ana.post("/api/purchases/99/sales", json={"price_nio": "1.00"}).status_code == 404
    assert ana.delete("/api/purchases/99").status_code == 404
    assert ana.delete("/api/sales/99").status_code == 404


def test_without_a_session_every_endpoint_is_401(database: Engine, ids: dict[str, int]) -> None:
    client = TestClient(app, base_url="https://testserver")
    for method, path in (
        ("GET", "/api/purchases"),
        ("POST", "/api/purchases"),
        ("DELETE", "/api/purchases/1"),
        ("POST", "/api/purchases/1/sales"),
        ("DELETE", "/api/sales/1"),
    ):
        assert client.request(method, path, json={}).status_code == 401


# POST /api/purchases


def test_a_purchase_keeps_shipping_and_the_expected_profit(
    ana: TestClient, database: Engine
) -> None:
    product_id = add_find(database)  # $99, 1.2 lb, Siman C$6,500: a profit of $52.88

    bought = buy(ana, product_id, "99.00", quantity=2)

    assert bought == {
        "purchase_id": 1,
        "product_id": product_id,
        "name": "JBL Charge 6",
        "quantity": 2,
        "paid_usd": "99.00",
        "shipping_usd": "8.40",
        "expected_profit_usd": "52.88",
        "bought_on": "2026-12-17",
        "sold": 0,
        "real_profit_usd": "0.00",
        "sales": [],
    }
    assert purchases(ana) == [bought]


def test_the_expected_profit_uses_the_price_really_paid(ana: TestClient, database: Engine) -> None:
    product_id = add_find(database)

    assert buy(ana, product_id, "89.00")["expected_profit_usd"] == "62.88"


def test_a_purchase_with_no_local_price_has_no_expected_profit(
    ana: TestClient, database: Engine
) -> None:
    product_id = add_find(database, local=None)

    assert buy(ana, product_id)["expected_profit_usd"] is None


def test_a_purchase_of_a_product_with_no_weight_needs_one(
    ana: TestClient, database: Engine
) -> None:
    product_id = add_find(database, weight=None, category=None)

    response = ana.post(
        "/api/purchases", json={"product_id": product_id, "quantity": 1, "paid_usd": "99.00"}
    )

    assert response.status_code == 409
    assert response.json()["code"] == "weight_needed"
    assert count(database, Purchase) == 0


def test_an_unknown_product_is_404(ana: TestClient, ids: dict[str, int]) -> None:
    response = ana.post("/api/purchases", json={"product_id": 99, "quantity": 1, "paid_usd": "1"})

    assert response.status_code == 404


def test_a_purchase_can_be_dated_earlier_but_not_later(ana: TestClient, database: Engine) -> None:
    product_id = add_find(database)

    assert buy(ana, product_id, bought_on="2026-12-01")["bought_on"] == "2026-12-01"
    response = ana.post(
        "/api/purchases",
        json={
            "product_id": product_id,
            "quantity": 1,
            "paid_usd": "99.00",
            "bought_on": "2026-12-18",
        },
    )
    assert response.status_code == 422
    assert response.json()["code"] == "date_in_future"


@pytest.mark.parametrize("paid", ["99,00", "-1", "0", "0.00", "abc", "", "9.999", "1234567"])
def test_a_price_paid_that_is_not_a_number_is_refused(
    ana: TestClient, database: Engine, paid: str
) -> None:
    product_id = add_find(database)

    response = ana.post(
        "/api/purchases", json={"product_id": product_id, "quantity": 1, "paid_usd": paid}
    )

    assert response.status_code == 422
    assert response.json()["code"] == "price_looks_wrong"


@pytest.mark.parametrize("quantity", [0, -1, 100])
def test_a_quantity_from_1_to_99(ana: TestClient, database: Engine, quantity: int) -> None:
    product_id = add_find(database)

    response = ana.post(
        "/api/purchases", json={"product_id": product_id, "quantity": quantity, "paid_usd": "9"}
    )

    assert response.status_code == 422


def test_the_newest_purchase_comes_first(ana: TestClient, database: Engine) -> None:
    product_id = add_find(database)
    old = buy(ana, product_id, bought_on="2026-12-01")
    new = buy(ana, product_id)

    assert [p["purchase_id"] for p in purchases(ana)] == [new["purchase_id"], old["purchase_id"]]


# POST /api/purchases/{id}/sales


def test_a_sale_shows_the_real_profit_next_to_the_expected_one(
    ana: TestClient, database: Engine
) -> None:
    product_id = add_find(database)
    purchase_id = buy(ana, product_id, quantity=2)["purchase_id"]

    sell(ana, purchase_id, "5980.00")
    after = sell(ana, purchase_id, "6000.00", sold_on="2026-12-16")

    assert after["expected_profit_usd"] == "52.88"
    assert after["sold"] == 2
    # C$6,000 at 36.6243 is $163.83; less $3, $8.40 and $99 leaves $53.43. Sales are by date.
    assert [(s["price_nio"], s["sold_on"], s["profit_usd"]) for s in after["sales"]] == [
        ("6000.00", "2026-12-16", "53.43"),
        ("5980.00", "2026-12-17", "52.88"),
    ]
    assert after["sales"][0]["nio_per_usd"] == "36.6243"
    assert after["sales"][0]["sale_cost_usd"] == "3.00"
    assert after["real_profit_usd"] == "106.31"
    assert purchases(ana) == [after]


def test_changing_the_settings_later_leaves_a_sales_profit_alone(
    ana: TestClient, database: Engine
) -> None:
    product_id = add_find(database)
    purchase_id = buy(ana, product_id)["purchase_id"]
    sell(ana, purchase_id, "5980.00")

    settings.change(
        database,
        {
            "nio_per_usd": Decimal("40"),
            "sale_cost": Decimal("10"),
            "shipping_per_lb": Decimal("20"),
        },
    )

    [purchase] = purchases(ana)
    assert (purchase["shipping_usd"], purchase["expected_profit_usd"]) == ("8.40", "52.88")
    assert purchase["sales"][0]["profit_usd"] == "52.88"


def test_no_more_units_can_be_sold_than_were_bought(ana: TestClient, database: Engine) -> None:
    product_id = add_find(database)
    purchase_id = buy(ana, product_id, quantity=1)["purchase_id"]
    sell(ana, purchase_id)

    response = ana.post(f"/api/purchases/{purchase_id}/sales", json={"price_nio": "5980.00"})

    assert response.status_code == 409
    assert response.json()["code"] == "all_sold"
    assert count(database, Sale) == 1


@pytest.mark.parametrize("price", ["5,980", "0", "-5", "abc", "1.234", "123456789"])
def test_a_sale_price_that_is_not_a_number_is_refused(
    ana: TestClient, database: Engine, price: str
) -> None:
    purchase_id = buy(ana, add_find(database))["purchase_id"]

    response = ana.post(f"/api/purchases/{purchase_id}/sales", json={"price_nio": price})

    assert response.status_code == 422
    assert response.json()["code"] == "price_looks_wrong"


def test_a_sale_cannot_be_dated_later_than_today(ana: TestClient, database: Engine) -> None:
    purchase_id = buy(ana, add_find(database))["purchase_id"]

    response = ana.post(
        f"/api/purchases/{purchase_id}/sales",
        json={"price_nio": "5980.00", "sold_on": "2026-12-18"},
    )

    assert response.json()["code"] == "date_in_future"


# Deleting


def test_deleting_a_purchase_deletes_its_sales(ana: TestClient, database: Engine) -> None:
    purchase_id = buy(ana, add_find(database), quantity=2)["purchase_id"]
    sell(ana, purchase_id)

    assert ana.delete(f"/api/purchases/{purchase_id}").status_code == 204

    assert purchases(ana) == []
    assert (count(database, Purchase), count(database, Sale)) == (0, 0)


def test_deleting_a_sale_makes_the_unit_unsold_again(ana: TestClient, database: Engine) -> None:
    purchase_id = buy(ana, add_find(database))["purchase_id"]
    sale_id = sell(ana, purchase_id)["sales"][0]["sale_id"]

    assert ana.delete(f"/api/sales/{sale_id}").status_code == 204

    [purchase] = purchases(ana)
    assert (purchase["sold"], purchase["real_profit_usd"]) == (0, "0.00")
    sell(ana, purchase_id)


# rule.real_profit


def test_real_profit_is_the_expected_profit_for_the_expected_price() -> None:
    answer = rule.decide(
        Decimal("99"), Decimal("1.2"), False, [rule.LocalPrice(Decimal("6500"), date.min)], date.min
    )
    assert answer.sell_nio is not None
    real = rule.real_profit(
        answer.sell_nio,
        rule.DEFAULT_SETTINGS.nio_per_usd,
        rule.DEFAULT_SETTINGS.sale_cost,
        answer.shipping_usd,
        Decimal("99"),
    )
    assert real == answer.profit_usd == Decimal("52.88")
    assert rule.real_profit(
        Decimal("3000"), Decimal("36.6243"), Decimal("3"), Decimal("8.40"), Decimal("99")
    ) == Decimal("-28.49")
