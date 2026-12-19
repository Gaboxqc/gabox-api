"""Learning from own sales (task 24), against the test PostgreSQL. After a seller's first sale of a
product, their own last sale price replaces the local price for them, and for nobody else."""

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from api.vendor import rule
from tests.vendor.test_vendor_api import add_find, finds
from tests.vendor.test_vendor_prices import checks, type_price
from tests.vendor.test_vendor_purchases import buy, sell


def only(client: TestClient) -> dict[str, Any]:
    [item] = finds(client)
    return item


# The check in tasks.md


def test_a_sellers_last_sale_changes_the_maximum_for_them_and_nobody_else(
    ana: TestClient, luis: TestClient, database: Engine
) -> None:
    product_id = add_find(database)  # Siman C$6,500: a maximum of $119.82 for everyone
    assert only(ana)["max_usd"] == only(luis)["max_usd"] == "119.82"

    sell(ana, buy(ana, product_id)["purchase_id"], "7000.00")

    # C$7,000 as it is, without the 8%: $191.13; less $3, over 1.25, less $8.40 shipping.
    mine = only(ana)
    assert (mine["max_usd"], mine["sell_nio"], mine["profit_usd"]) == ("142.10", "7000.00", "80.73")
    assert mine["own_sale"] == {"price_nio": "7000.00", "sold_on": "2026-12-17"}
    theirs = only(luis)
    assert (theirs["max_usd"], theirs["sell_nio"], theirs["own_sale"]) == (
        "119.82",
        "5980.00",
        None,
    )
    assert "7000" not in luis.get("/api/finds").text


# Which sale


def test_the_last_sale_by_date_counts_even_if_recorded_first(
    ana: TestClient, database: Engine
) -> None:
    product_id = add_find(database)
    purchase_id = buy(ana, product_id, quantity=2)["purchase_id"]
    sell(ana, purchase_id, "7000.00", sold_on="2026-12-16")
    sell(ana, purchase_id, "6800.00", sold_on="2026-12-10")

    assert only(ana)["own_sale"] == {"price_nio": "7000.00", "sold_on": "2026-12-16"}


def test_deleting_the_sale_brings_the_local_prices_back(ana: TestClient, database: Engine) -> None:
    product_id = add_find(database)
    sale_id = sell(ana, buy(ana, product_id)["purchase_id"], "7000.00")["sales"][0]["sale_id"]

    assert ana.delete(f"/api/sales/{sale_id}").status_code == 204

    item = only(ana)
    assert (item["max_usd"], item["own_sale"]) == ("119.82", None)


def test_a_low_sale_makes_it_a_skip_for_that_seller_only(
    ana: TestClient, luis: TestClient, database: Engine
) -> None:
    product_id = add_find(database)

    sell(ana, buy(ana, product_id)["purchase_id"], "4000.00")

    assert finds(ana) == []
    assert only(luis)["max_usd"] == "119.82"


def test_a_sold_product_needs_no_local_price_for_its_seller(
    ana: TestClient, luis: TestClient, database: Engine
) -> None:
    product_id = add_find(database, local=None)
    assert [c["product_id"] for c in checks(ana)] == [product_id]

    sell(ana, buy(ana, product_id)["purchase_id"], "7000.00")

    assert only(ana)["prices"] == []
    assert checks(ana) == []
    assert finds(luis) == []
    assert [c["product_id"] for c in checks(luis)] == [product_id]


def test_a_typed_price_answers_with_the_sellers_own_sale(ana: TestClient, database: Engine) -> None:
    product_id = add_find(database, local=None)
    sell(ana, buy(ana, product_id)["purchase_id"], "7000.00")

    added = type_price(ana, product_id, "5000.00")

    assert (added["answer"]["sell_nio"], added["answer"]["max_usd"]) == ("7000.00", "142.10")


def test_a_new_purchase_expects_the_sellers_own_sale_price(
    ana: TestClient, database: Engine
) -> None:
    product_id = add_find(database)
    sell(ana, buy(ana, product_id)["purchase_id"], "7000.00")

    assert buy(ana, product_id)["expected_profit_usd"] == "80.73"


# rule.decide


def test_an_own_sale_replaces_every_local_price_as_it_is_and_never_expires() -> None:
    cheap = [rule.LocalPrice(Decimal("5000"), date(2026, 12, 17))]
    answer = rule.decide(
        Decimal("99"), Decimal("1.2"), False, cheap, date(2027, 6, 1), own_sale_nio=Decimal("7000")
    )
    assert (answer.verdict, answer.sell_nio, answer.max_usd) == (
        rule.Verdict.BUY,
        Decimal("7000.00"),
        Decimal("142.10"),
    )
    assert (
        rule.decide(
            Decimal("99"),
            Decimal("1.2"),
            False,
            [],
            date(2026, 12, 17),
            own_sale_nio=Decimal("7000"),
        )
        == answer
    )
