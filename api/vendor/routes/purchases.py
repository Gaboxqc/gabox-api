"""Mis compras (task 22): a seller's own purchases and sales. `GET /api/purchases` lists them,
`POST /api/purchases` and `POST /api/purchases/{id}/sales` record them, and `DELETE` removes them.

Nobody sees another seller's purchases or sales: every query takes the account from the session,
and another seller's id answers 404, as if it did not exist."""

import re
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import Engine, delete, func, select
from sqlalchemy.orm import Session

from api.vendor import rule, settings
from api.vendor.accounts import SignedIn
from api.vendor.models import Product, Purchase, Sale
from api.vendor.routes import ApiError, get_clock, get_engine
from api.vendor.routes.finds import local_prices, managua_date, money, own_sales, weight_of
from api.vendor.routes.login import current_account

router = APIRouter()

USD_TEXT = re.compile(r"[0-9]{1,6}(\.[0-9]{1,2})?")
NIO_TEXT = re.compile(r"[0-9]{1,8}(\.[0-9]{1,2})?")


class NewPurchase(BaseModel):
    """Units bought, with the price paid for each, in dollars, as text. `bought_on` is today in
    Managua if left out."""

    product_id: int
    quantity: int = Field(ge=1, le=99)
    paid_usd: str
    bought_on: date | None = None


class NewSale(BaseModel):
    """One unit sold, for a price in córdobas as text. `sold_on` is today in Managua if left
    out."""

    price_nio: str
    sold_on: date | None = None


class SaleOut(BaseModel):
    sale_id: int
    price_nio: str
    nio_per_usd: str
    sale_cost_usd: str
    sold_on: date
    profit_usd: str


class PurchaseOut(BaseModel):
    """A purchase with its sales. Money is per unit, except `real_profit_usd`, which adds up every
    sale. `expected_profit_usd` is empty if no local price counted when it was bought."""

    purchase_id: int
    product_id: int
    name: str
    quantity: int
    paid_usd: str
    shipping_usd: str
    expected_profit_usd: str | None
    bought_on: date
    sold: int
    real_profit_usd: str
    sales: list[SaleOut]


class Purchases(BaseModel):
    items: list[PurchaseOut]


def amount(text: str, pattern: re.Pattern[str], code: str, what: str) -> Decimal:
    if not pattern.fullmatch(text) or Decimal(text) <= 0:
        raise ApiError(422, code, f"The {what} is not a number above 0.")
    return Decimal(text)


def day(given: date | None, now: datetime) -> date:
    today = managua_date(now)
    if given is None:
        return today
    if given > today:
        raise ApiError(422, "date_in_future", "The date is after today.")
    return given


def shown(purchase: Purchase, name: str, sales: list[Sale]) -> PurchaseOut:
    profits = [
        rule.real_profit(
            s.price_nio, s.nio_per_usd, s.sale_cost_usd, purchase.shipping_usd, purchase.paid_usd
        )
        for s in sales
    ]
    return PurchaseOut(
        purchase_id=purchase.id,
        product_id=purchase.product_id,
        name=name,
        quantity=purchase.quantity,
        paid_usd=money(purchase.paid_usd),
        shipping_usd=money(purchase.shipping_usd),
        expected_profit_usd=(
            money(purchase.expected_profit_usd)
            if purchase.expected_profit_usd is not None
            else None
        ),
        bought_on=purchase.bought_on,
        sold=len(sales),
        real_profit_usd=money(sum(profits, Decimal(0))),
        sales=[
            SaleOut(
                sale_id=s.id,
                price_nio=money(s.price_nio),
                nio_per_usd=f"{s.nio_per_usd:.4f}",
                sale_cost_usd=money(s.sale_cost_usd),
                sold_on=s.sold_on,
                profit_usd=money(profit),
            )
            for s, profit in zip(sales, profits, strict=True)
        ],
    )


def own_purchases(
    session: Session, account_id: int, purchase_id: int | None = None
) -> list[PurchaseOut]:
    """The seller's purchases with their sales, newest first, or only one of them."""
    query = (
        select(Purchase, Product.name)
        .join(Product, Product.id == Purchase.product_id)
        .where(Purchase.account_id == account_id)
        .order_by(Purchase.bought_on.desc(), Purchase.id.desc())
    )
    if purchase_id is not None:
        query = query.where(Purchase.id == purchase_id)
    rows = session.execute(query).all()
    sales: dict[int, list[Sale]] = {}
    for sale in session.scalars(
        select(Sale)
        .where(Sale.purchase_id.in_([purchase.id for purchase, _ in rows]))
        .order_by(Sale.sold_on, Sale.id)
    ):
        sales.setdefault(sale.purchase_id, []).append(sale)
    return [shown(purchase, name, sales.get(purchase.id, [])) for purchase, name in rows]


@router.get("/purchases")
def get_purchases(
    engine: Annotated[Engine, Depends(get_engine)],
    account: Annotated[SignedIn, Depends(current_account)],
) -> Purchases:
    """Your own purchases, newest first, each with its sales and real profit."""
    with Session(engine) as session:
        return Purchases(items=own_purchases(session, account.id))


@router.post("/purchases", status_code=201)
def post_purchase(
    new: NewPurchase,
    engine: Annotated[Engine, Depends(get_engine)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    account: Annotated[SignedIn, Depends(current_account)],
) -> PurchaseOut:
    """Record a purchase. Shipping comes from the product's weight, and the expected profit from
    the rule with the price really paid and the local prices that count now, or the seller's own
    last sale of the product if they have sold it."""
    paid = amount(new.paid_usd, USD_TEXT, "price_looks_wrong", "price paid")
    now = clock()
    bought_on = day(new.bought_on, now)
    today = managua_date(now)
    with Session(engine) as session:
        product = session.get(Product, new.product_id)
        if product is None:
            raise ApiError(404, "not_found", "There is no such product.")
        weight, _ = weight_of(product)
        if weight is None and not product.is_phone:
            raise ApiError(409, "weight_needed", "The product needs a weight first.")
        shared = settings.load(session)
        prices = local_prices(session, [product.id], today, account.id).get(product.id, [])
        # The rule, with what was really paid in place of a deal's price.
        local = [rule.LocalPrice(Decimal(p.price_nio), p.seen_on) for p in prices]
        own_sale = own_sales(session, [product.id], account.id).get(product.id)
        answer = rule.decide(
            paid,
            weight or Decimal(0),
            product.is_phone,
            local,
            today,
            shared,
            own_sale_nio=Decimal(own_sale.price_nio) if own_sale is not None else None,
        )
        purchase = Purchase(
            account_id=account.id,
            product_id=product.id,
            quantity=new.quantity,
            paid_usd=paid,
            shipping_usd=answer.shipping_usd,
            expected_profit_usd=answer.profit_usd,
            bought_on=bought_on,
        )
        session.add(purchase)
        session.commit()
        return shown(purchase, product.name, [])


@router.delete("/purchases/{purchase_id}", status_code=204)
def delete_purchase(
    purchase_id: int,
    engine: Annotated[Engine, Depends(get_engine)],
    account: Annotated[SignedIn, Depends(current_account)],
) -> Response:
    """Delete one of your purchases, and its sales with it."""
    with Session(engine) as session:
        gone = session.execute(
            delete(Purchase)
            .where(Purchase.id == purchase_id, Purchase.account_id == account.id)
            .returning(Purchase.id)
        ).first()
        session.commit()
    if gone is None:
        raise ApiError(404, "not_found", "There is no such purchase of yours.")
    return Response(status_code=204)


@router.post("/purchases/{purchase_id}/sales", status_code=201)
def post_sale(
    purchase_id: int,
    new: NewSale,
    engine: Annotated[Engine, Depends(get_engine)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    account: Annotated[SignedIn, Depends(current_account)],
) -> PurchaseOut:
    """Record one unit of a purchase as sold, and answer with the purchase. The exchange rate and
    the cost of a sale are the settings' numbers now."""
    price = amount(new.price_nio, NIO_TEXT, "price_looks_wrong", "price")
    sold_on = day(new.sold_on, clock())
    with Session(engine) as session:
        # Locked, so two sales sent together cannot sell more units than were bought.
        purchase = session.scalars(
            select(Purchase)
            .where(Purchase.id == purchase_id, Purchase.account_id == account.id)
            .with_for_update()
        ).first()
        if purchase is None:
            raise ApiError(404, "not_found", "There is no such purchase of yours.")
        sold = (
            session.scalar(
                select(func.count()).select_from(Sale).where(Sale.purchase_id == purchase.id)
            )
            or 0
        )
        if sold >= purchase.quantity:
            raise ApiError(409, "all_sold", "Every unit of this purchase is already sold.")
        shared = settings.load(session)
        session.add(
            Sale(
                purchase_id=purchase.id,
                price_nio=price,
                nio_per_usd=shared.nio_per_usd,
                sale_cost_usd=shared.sale_cost,
                sold_on=sold_on,
            )
        )
        session.commit()
        return own_purchases(session, account.id, purchase.id)[0]


@router.delete("/sales/{sale_id}", status_code=204)
def delete_sale(
    sale_id: int,
    engine: Annotated[Engine, Depends(get_engine)],
    account: Annotated[SignedIn, Depends(current_account)],
) -> Response:
    """Delete one of your sales. The unit counts as unsold again."""
    with Session(engine) as session:
        gone = session.execute(
            delete(Sale)
            .where(
                Sale.id == sale_id,
                Sale.purchase_id.in_(select(Purchase.id).where(Purchase.account_id == account.id)),
            )
            .returning(Sale.id)
        ).first()
        session.commit()
    if gone is None:
        raise ApiError(404, "not_found", "There is no such sale of yours.")
    return Response(status_code=204)
