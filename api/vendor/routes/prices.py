"""Precios (task 19): local prices typed by hand. `GET /api/price-checks` says which prices to look
up, `POST /api/products/{id}/prices` adds one, `DELETE /api/prices/{id}` deletes your own.

A typed price counts for every seller, like a shop price, and nobody sees who typed it."""

import re
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session

from api.vendor import rule, settings
from api.vendor.accounts import SignedIn
from api.vendor.models import Product, TypedPrice
from api.vendor.routes import ApiError, get_clock, get_engine
from api.vendor.routes.finds import (
    Price,
    answer_for,
    live_deals,
    local_prices,
    managua_date,
    money,
    own_sales,
    weight_of,
)
from api.vendor.routes.login import current_account

router = APIRouter()

# At most this many prices to look up, as requirements.md says.
CHECKS = 20
# A typed price under this share of the Amazon price is usually a typo or a used product.
LOOKS_LOW = Decimal("0.60")
PRICE_TEXT = re.compile(r"[0-9]{1,8}(\.[0-9]{1,2})?")
MARKETPLACE_SEARCH = "https://www.facebook.com/marketplace/search/?query="

Where = Literal["marketplace", "encuentra24", "other_shop"]


class PriceCheck(BaseModel):
    """A product with a live deal and no local price that counts. `needed_nio` is the lowest
    local price that would make it a Buy. With no weight and no estimate, shipping and the price
    needed are empty: it needs a weight first (task 21)."""

    product_id: int
    name: str
    amazon_usd: str
    shipping_usd: str | None
    weight_lb: str | None
    weight_source: str | None
    needed_nio: str | None
    deal_url: str
    search_url: str


class PriceChecks(BaseModel):
    items: list[PriceCheck]


class NewPrice(BaseModel):
    """A price in córdobas, as text, for a new product. `confirm` sends one that looks too low."""

    price_nio: str
    where: Where
    confirm: bool = False


class Answer(BaseModel):
    """The rule's answer for the product with every price that counts now. `verdict` is buy,
    skip or price_needed, or weight_needed while nobody has given its weight."""

    verdict: str
    shipping_usd: str | None
    max_usd: str | None
    sell_nio: str | None
    profit_usd: str | None


class Added(BaseModel):
    price: Price
    answer: Answer


@router.get("/price-checks")
def get_price_checks(
    engine: Annotated[Engine, Depends(get_engine)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    account: Annotated[SignedIn, Depends(current_account)],
) -> PriceChecks:
    """Up to 20 prices to look up, best chance first: the lowest price needed compared with the
    Amazon price, so the easiest one to find comes first. Products that need a weight come last,
    so a seller can give it."""
    now = clock()
    today = managua_date(now)
    with Session(engine) as session:
        shared = settings.load(session)
        deals = live_deals(session, now)
        # A product the seller has sold has its price for them: their own last sale.
        priced = set(local_prices(session, deals, today, account.id))
        priced |= set(own_sales(session, deals, account.id))
        checks: list[tuple[Decimal | None, PriceCheck]] = []
        for product in session.scalars(select(Product).where(Product.id.in_(deals))):
            if product.id in priced:
                continue
            deal = deals[product.id]
            weight, source = weight_of(product)
            check = PriceCheck(
                product_id=product.id,
                name=product.name,
                amazon_usd=money(deal.price_usd),
                shipping_usd=None,
                weight_lb=None,
                weight_source=None,
                needed_nio=None,
                deal_url=deal.url,
                search_url=MARKETPLACE_SEARCH + quote(product.name, safe=""),
            )
            if weight is None and not product.is_phone:
                checks.append((None, check))
                continue
            weight = weight or Decimal(0)
            needed = rule.price_needed(deal.price_usd, weight, product.is_phone, shared)
            check.shipping_usd = money(rule.shipping(weight, product.is_phone, shared))
            check.weight_lb = money(weight) if source is not None else None
            check.weight_source = source
            check.needed_nio = money(needed)
            checks.append((needed / (deal.price_usd * shared.nio_per_usd), check))
    checks.sort(key=lambda c: (c[0] is None, c[0] or 0, c[1].product_id))
    return PriceChecks(items=[check for _, check in checks[:CHECKS]])


@router.post("/products/{product_id}/prices", status_code=201)
def post_price(
    product_id: int,
    new: NewPrice,
    engine: Annotated[Engine, Depends(get_engine)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    account: Annotated[SignedIn, Depends(current_account)],
) -> Added:
    """Add a local price seen today for a product with a live deal, and answer again with it."""
    if not PRICE_TEXT.fullmatch(new.price_nio) or Decimal(new.price_nio) <= 0:
        raise ApiError(422, "price_looks_wrong", "The price is not a number of córdobas above 0.")
    price_nio = Decimal(new.price_nio)
    now = clock()
    today = managua_date(now)
    with Session(engine) as session:
        product = session.get(Product, product_id)
        deal = live_deals(session, now).get(product_id)
        if product is None or deal is None:
            raise ApiError(404, "not_found", "There is no such product with a live deal.")
        shared = settings.load(session)
        if not new.confirm and price_nio < deal.price_usd * shared.nio_per_usd * LOOKS_LOW:
            raise ApiError(
                409,
                "price_looks_low",
                "The price is under 60% of the Amazon price. Send it with confirm.",
            )
        typed = TypedPrice(
            product_id=product_id,
            price_nio=price_nio,
            seen_at=new.where,
            typed=now,
            account_id=account.id,
        )
        session.add(typed)
        session.commit()
        prices = local_prices(session, [product_id], today, account.id).get(product_id, [])
        own_sale = own_sales(session, [product_id], account.id).get(product_id)
        answer = answer_for(product, deal, prices, today, shared, own_sale)
        price = next(p for p in prices if p.typed_price_id == typed.id)
    if answer is None:
        shown = Answer(
            verdict="weight_needed", shipping_usd=None, max_usd=None, sell_nio=None, profit_usd=None
        )
    else:
        shown = Answer(
            verdict=answer.verdict.value,
            shipping_usd=money(answer.shipping_usd),
            max_usd=money(answer.max_usd) if answer.max_usd is not None else None,
            sell_nio=money(answer.sell_nio) if answer.sell_nio is not None else None,
            profit_usd=money(answer.profit_usd) if answer.profit_usd is not None else None,
        )
    return Added(price=price, answer=shown)


@router.delete("/prices/{price_id}", status_code=204)
def delete_price(
    price_id: int,
    engine: Annotated[Engine, Depends(get_engine)],
    account: Annotated[SignedIn, Depends(current_account)],
) -> Response:
    """Delete a price you typed. Another seller's price answers 404, as if it did not exist."""
    with Session(engine) as session:
        gone = session.execute(
            delete(TypedPrice)
            .where(TypedPrice.id == price_id, TypedPrice.account_id == account.id)
            .returning(TypedPrice.id)
        ).first()
        session.commit()
    if gone is None:
        raise ApiError(404, "not_found", "There is no such price of yours.")
    return Response(status_code=204)
