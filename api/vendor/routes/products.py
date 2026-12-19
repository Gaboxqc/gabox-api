"""Fixing mistakes (task 21): `PATCH /api/products/{id}` corrects a weight, and
`POST /api/products/{id}/matches/{item_id}/reject` marks a match as wrong.

Products and matches are shared, so any seller may fix them, and the fix counts for everyone. A
rejected match is never touched by the search again, so it does not come back.

The listing (task 25): `GET /api/products/{id}/listing` is a Spanish text for Marketplace with the
seller's own selling price. Vendor only writes it; the seller copies it and posts it themselves."""

import re
from collections.abc import Callable
from datetime import datetime
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import Engine, update
from sqlalchemy.orm import Session

from api.vendor import rule, settings
from api.vendor.accounts import SignedIn
from api.vendor.models import Match, Product
from api.vendor.routes import ApiError, get_clock, get_engine
from api.vendor.routes.finds import local_prices, managua_date, money, own_sales
from api.vendor.routes.login import current_account

router = APIRouter()

# Where a weight came from when a seller typed it from the Amazon page.
SELLER = "seller"
WEIGHT_TEXT = re.compile(r"[0-9]{1,3}(\.[0-9]{1,2})?")
MOST_LB = Decimal(200)


class WeightChange(BaseModel):
    """Pounds, as text, from the Amazon page: "1.20"."""

    weight_lb: str


class ProductWeight(BaseModel):
    product_id: int
    weight_lb: str
    weight_source: str


class Rejected(BaseModel):
    product_id: int
    shop_item_id: int
    rejected: bool


@router.patch("/products/{product_id}")
def patch_product(
    product_id: int, change: WeightChange, engine: Annotated[Engine, Depends(get_engine)]
) -> ProductWeight:
    """Correct a product's weight. It replaces any estimate, for every seller."""
    text = change.weight_lb.strip()
    if not WEIGHT_TEXT.fullmatch(text) or not Decimal(0) < Decimal(text) <= MOST_LB:
        raise ApiError(
            422, "weight_looks_wrong", "The weight must be pounds above 0 and up to 200, like 1.20."
        )
    weight = Decimal(text)
    with Session(engine) as session:
        product = session.get(Product, product_id, with_for_update=True)
        if product is None:
            raise ApiError(404, "not_found", "There is no such product.")
        product.weight_lb = weight
        product.weight_source = SELLER
        session.commit()
    return ProductWeight(product_id=product_id, weight_lb=money(weight), weight_source=SELLER)


@router.post("/products/{product_id}/matches/{item_id}/reject")
def reject_match(
    product_id: int, item_id: int, engine: Annotated[Engine, Depends(get_engine)]
) -> Rejected:
    """Mark a match as wrong. It stops counting for everyone and never comes back. Rejecting it
    again changes nothing."""
    with Session(engine) as session:
        found = session.execute(
            update(Match)
            .where(Match.product_id == product_id, Match.shop_item_id == item_id)
            .values(rejected=True)
            .returning(Match.id)
        ).first()
        session.commit()
    if found is None:
        raise ApiError(404, "not_found", "There is no such match.")
    return Rejected(product_id=product_id, shop_item_id=item_id, rejected=True)


class Listing(BaseModel):
    product_id: int
    text: str


def listing_text(name: str, sell_nio: Decimal) -> str:
    """Name, condition and price, in Spanish. The price is the one Comprar shows, to the cent, then
    rounded down to whole córdobas, since Marketplace takes whole numbers (decision 029)."""
    whole = sell_nio.quantize(Decimal("0.01"), ROUND_HALF_UP).quantize(Decimal(1), ROUND_FLOOR)
    return f"{name}\nNuevo, sellado.\nPrecio: C${whole:,}"


@router.get("/products/{product_id}/listing")
def get_listing(
    product_id: int,
    engine: Annotated[Engine, Depends(get_engine)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    account: Annotated[SignedIn, Depends(current_account)],
) -> Listing:
    """The text to paste on Marketplace. The price is this seller's selling price: their own last
    sale if they have one, else 8% under the cheapest local price that counts. It does not need a
    live deal, since a seller lists what they already bought."""
    today = managua_date(clock())
    with Session(engine) as session:
        product = session.get(Product, product_id)
        if product is None:
            raise ApiError(404, "not_found", "There is no such product.")
        prices = local_prices(session, [product_id], today, account.id).get(product_id, [])
        own_sale = own_sales(session, [product_id], account.id).get(product_id)
        sell_nio = rule.selling_price(
            [rule.LocalPrice(Decimal(p.price_nio), p.seen_on) for p in prices],
            today,
            settings.load(session),
            own_sale_nio=Decimal(own_sale.price_nio) if own_sale is not None else None,
        )
        name = product.name
    if sell_nio is None:
        raise ApiError(404, "no_price", "There is no local price for this product yet.")
    return Listing(product_id=product_id, text=listing_text(name, sell_nio))
