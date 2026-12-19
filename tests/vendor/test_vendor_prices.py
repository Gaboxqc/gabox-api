"""Typed prices (task 19), against the test PostgreSQL. Two sellers, "ana" and "luis" (fixtures in
conftest.py): a price one types changes the answer for the other, who never learns who typed it."""

from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from api.vendor import rule
from api.vendor.models import TypedPrice
from tests.vendor.common import NOW
from tests.vendor.test_vendor_api import add_find, finds


def type_price(
    client: TestClient,
    product_id: int,
    price: str = "6500.00",
    where: str = "marketplace",
    **extra: Any,
) -> Any:
    response = client.post(
        f"/api/products/{product_id}/prices", json={"price_nio": price, "where": where, **extra}
    )
    assert response.status_code == 201, response.text
    return response.json()


def checks(client: TestClient) -> list[dict[str, Any]]:
    response = client.get("/api/price-checks")
    assert response.status_code == 200
    items: list[dict[str, Any]] = response.json()["items"]
    return items


def typed_count(engine: Engine) -> int:
    with Session(engine) as session:
        return session.scalar(select(func.count()).select_from(TypedPrice)) or 0


# The check in tasks.md


def test_a_price_typed_by_one_account_changes_the_answer_for_another(
    ana: TestClient, luis: TestClient, database: Engine
) -> None:
    product_id = add_find(database, local=None)
    assert finds(luis) == []
    assert [c["product_id"] for c in checks(luis)] == [product_id]

    type_price(ana, product_id, "6500.00", "encuentra24")

    response = luis.get("/api/finds")
    [item] = response.json()["items"]
    assert (item["max_usd"], item["profit_usd"]) == ("119.82", "52.88")
    assert item["prices"] == [
        {
            "source": "encuentra24",
            "price_nio": "6500.00",
            "seen_on": "2026-12-17",
            "url": None,
            "shop_item_id": None,
            "typed_price_id": 1,
            "mine": False,
        }
    ]
    assert checks(luis) == []
    # Nobody can see who typed it: the price above has every field there is, and no name or
    # account appears anywhere in the answers.
    for text in (response.text, luis.get("/api/price-checks").text):
        assert "ana" not in text.lower()
        assert "account" not in text


def test_the_seller_who_typed_a_price_sees_it_as_theirs(ana: TestClient, database: Engine) -> None:
    product_id = add_find(database, local=None)

    added = type_price(ana, product_id)

    assert added["price"]["mine"] is True
    assert finds(ana)[0]["prices"][0]["mine"] is True


# POST /api/products/{id}/prices


def test_adding_a_price_returns_the_new_answer(ana: TestClient, database: Engine) -> None:
    product_id = add_find(database, local=None)

    added = type_price(ana, product_id, "6500.00")

    assert added == {
        "price": {
            "source": "marketplace",
            "price_nio": "6500.00",
            "seen_on": "2026-12-17",
            "url": None,
            "shop_item_id": None,
            "typed_price_id": 1,
            "mine": True,
        },
        "answer": {
            "verdict": "buy",
            "shipping_usd": "8.40",
            "max_usd": "119.82",
            "sell_nio": "5980.00",
            "profit_usd": "52.88",
        },
    }


def test_the_cheapest_price_decides_with_shop_prices_too(ana: TestClient, database: Engine) -> None:
    product_id = add_find(database, amazon="130.00")  # Siman's C$6,500 makes it a Skip

    added = type_price(ana, product_id, "9000.00")

    assert added["answer"]["verdict"] == "skip"
    assert added["answer"]["sell_nio"] == "5980.00"  # still from Siman, the cheapest


def test_a_product_without_weight_keeps_the_price_and_waits_for_one(
    ana: TestClient, database: Engine
) -> None:
    product_id = add_find(database, local=None, weight=None, category=None)

    added = type_price(ana, product_id)

    assert added["answer"] == {
        "verdict": "weight_needed",
        "shipping_usd": None,
        "max_usd": None,
        "sell_nio": None,
        "profit_usd": None,
    }
    assert typed_count(database) == 1


def test_a_price_under_60_percent_of_amazon_asks_for_confirmation(
    ana: TestClient, database: Engine
) -> None:
    product_id = add_find(database, local=None)  # $99 is C$3,625.81; 60% is C$2,175.483
    low = "2175.48"

    response = ana.post(
        f"/api/products/{product_id}/prices", json={"price_nio": low, "where": "marketplace"}
    )

    assert response.status_code == 409
    assert response.json()["code"] == "price_looks_low"
    assert typed_count(database) == 0
    assert type_price(ana, product_id, low, confirm=True)["price"]["price_nio"] == low
    assert type_price(ana, product_id, "2175.50")["answer"]["verdict"] == "skip"


@pytest.mark.parametrize(
    "price", ["6,500", "6.500,00", "-1", "0", "0.00", "abc", "", "65.001", "123456789"]
)
def test_a_price_that_is_not_a_number_is_refused(
    ana: TestClient, database: Engine, price: str
) -> None:
    product_id = add_find(database, local=None)

    response = ana.post(
        f"/api/products/{product_id}/prices",
        json={"price_nio": price, "where": "marketplace", "confirm": True},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "price_looks_wrong"
    assert typed_count(database) == 0


def test_an_unknown_place_is_refused(ana: TestClient, database: Engine) -> None:
    product_id = add_find(database, local=None)

    response = ana.post(
        f"/api/products/{product_id}/prices", json={"price_nio": "6500", "where": "amazon"}
    )

    assert response.status_code == 422
    assert typed_count(database) == 0


def test_a_product_without_a_live_deal_is_404(ana: TestClient, database: Engine) -> None:
    ended = add_find(database, local=None, ends=NOW - timedelta(minutes=1))

    for product_id in (ended, 999):
        response = ana.post(
            f"/api/products/{product_id}/prices", json={"price_nio": "6500", "where": "marketplace"}
        )
        assert response.status_code == 404
    assert typed_count(database) == 0


def test_a_typed_price_older_than_30_days_stops_counting(
    ana: TestClient, database: Engine, ids: dict[str, int]
) -> None:
    product_id = add_find(database, local=None)
    with Session(database) as session:
        session.add(
            TypedPrice(
                product_id=product_id,
                price_nio=Decimal("6500"),
                seen_at="marketplace",
                typed=NOW - timedelta(days=31),
                account_id=ids["ana"],
            )
        )
        session.commit()

    assert finds(ana) == []
    assert [c["product_id"] for c in checks(ana)] == [product_id]


# DELETE /api/prices/{id}


def test_a_seller_deletes_their_own_price(ana: TestClient, database: Engine) -> None:
    product_id = add_find(database, local=None)
    price_id = type_price(ana, product_id)["price"]["typed_price_id"]

    assert ana.delete(f"/api/prices/{price_id}").status_code == 204

    assert finds(ana) == []
    assert ana.delete(f"/api/prices/{price_id}").status_code == 404


def test_another_sellers_price_is_404_and_stays(
    ana: TestClient, luis: TestClient, database: Engine
) -> None:
    product_id = add_find(database, local=None)
    price_id = type_price(ana, product_id)["price"]["typed_price_id"]

    response = luis.delete(f"/api/prices/{price_id}")

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
    assert typed_count(database) == 1
    assert len(finds(luis)) == 1


# GET /api/price-checks


def test_a_price_check_shows_the_price_needed_and_a_marketplace_search(
    ana: TestClient, database: Engine
) -> None:
    product_id = add_find(database, "JBL Charge 6", local=None)

    [check] = checks(ana)

    needed = rule.price_needed(Decimal("99.00"), Decimal("1.20"), False)
    assert check == {
        "product_id": product_id,
        "name": "JBL Charge 6",
        "amazon_usd": "99.00",
        "shipping_usd": "8.40",
        "weight_lb": "1.20",
        "weight_source": "seller",
        "needed_nio": f"{needed:.2f}",
        "deal_url": f"https://www.dealnews.com/{product_id}.html",
        "search_url": "https://www.facebook.com/marketplace/search/?query=JBL%20Charge%206",
    }
    # The price needed is a Buy (test_rule.py checks that a cent less is not).
    assert type_price(ana, product_id, check["needed_nio"])["answer"]["verdict"] == "buy"


def test_price_checks_leave_out_what_needs_no_price(ana: TestClient, database: Engine) -> None:
    add_find(database, "JBL Flip 7")  # has a shop price that counts
    add_find(database, "JBL Clip 5", local=None, ends=NOW - timedelta(minutes=1))  # deal ended
    old = add_find(database, "JBL Xtreme 4", seen=NOW - timedelta(days=31))  # shop price too old
    phone = add_find(
        database,
        "Samsung Galaxy A57",
        amazon="200.00",
        local=None,
        weight=None,
        category="phone",
        is_phone=True,
    )

    assert sorted(c["product_id"] for c in checks(ana)) == sorted([old, phone])


def test_price_checks_come_best_chance_first_and_stop_at_20(
    ana: TestClient, database: Engine
) -> None:
    # The heavier the product, the higher the price needed compared with its Amazon price.
    made = [
        add_find(database, f"Sony Speaker {n}", local=None, weight=str(n)) for n in range(25, 0, -1)
    ]

    found = checks(ana)

    assert len(found) == 20
    assert [c["product_id"] for c in found] == list(reversed(made))[:20]


def test_a_product_that_needs_a_weight_comes_last_without_a_price_needed(
    ana: TestClient, database: Engine
) -> None:
    no_weight = add_find(database, "LG OLED TV", local=None, weight=None, category="tv")
    speaker = add_find(database, local=None)

    found = checks(ana)

    assert [c["product_id"] for c in found] == [speaker, no_weight]
    assert {
        k: found[1][k] for k in ("shipping_usd", "weight_lb", "weight_source", "needed_nio")
    } == {"shipping_usd": None, "weight_lb": None, "weight_source": None, "needed_nio": None}
