"""`GET /api/finds`: products worth buying now, most profit first. Buy or Skip is worked out here on
each request with `rule.py`, never saved."""

from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import Engine, or_, select
from sqlalchemy.orm import Session

from api.vendor import rule, settings, weights
from api.vendor.accounts import SignedIn
from api.vendor.models import Deal, Match, Product, Purchase, Sale, ShopItem, TypedPrice
from api.vendor.routes import MANAGUA, get_clock, get_engine
from api.vendor.routes.login import current_account

router = APIRouter()

# A deal disappears when its end date passes, or 7 days after it was posted.
DEAL_LIFE = timedelta(days=7)


class Price(BaseModel):
    """A local price that counts. From a shop, it has the shop's name, a link and `shop_item_id`.
    Typed by a seller, `source` says where it was seen (marketplace, encuentra24 or other_shop)
    and it has `typed_price_id` instead; `mine` is true only for the seller who typed it. Nothing
    says who typed it."""

    source: str
    price_nio: str
    seen_on: date
    url: str | None = None
    shop_item_id: int | None = None
    typed_price_id: int | None = None
    mine: bool = False


class OwnSale(BaseModel):
    """The seller's own last sale of the product. When there is one, it is the selling price for
    them, in place of every local price (decision 028)."""

    price_nio: str
    sold_on: date


class Find(BaseModel):
    product_id: int
    name: str
    amazon_usd: str
    shipping_usd: str
    weight_lb: str | None
    weight_source: str | None
    max_usd: str
    sell_nio: str
    profit_usd: str
    deal_url: str
    deal_seen_at: datetime
    prices: list[Price]
    own_sale: OwnSale | None = None


class Finds(BaseModel):
    items: list[Find]


def money(amount: Decimal) -> str:
    return f"{amount:.2f}"


def managua_date(when: datetime) -> date:
    return when.astimezone(MANAGUA).date()


def weight_of(product: Product) -> tuple[Decimal | None, str | None]:
    """The weight to ship by: the saved one, else an estimate for its kind, else none."""
    if product.weight_lb is not None:
        return product.weight_lb, product.weight_source
    guess = weights.estimate(product.category)
    return (guess, weights.ESTIMATE) if guess is not None else (None, None)


def live_deals(session: Session, now: datetime) -> dict[int, Deal]:
    """The cheapest live deal of each product, by product id."""
    deals: dict[int, Deal] = {}
    for deal in session.scalars(
        select(Deal).where(
            or_(Deal.ends.is_(None), Deal.ends > now), Deal.posted >= now - DEAL_LIFE
        )
    ):
        best = deals.get(deal.product_id)
        if best is None or deal.price_usd < best.price_usd:
            deals[deal.product_id] = deal
    return deals


def local_prices(
    session: Session, product_ids: Iterable[int], today: date, viewer_id: int
) -> dict[int, list[Price]]:
    """The local prices that count for each product, cheapest first: matched shop items in stock,
    and prices sellers typed. `viewer_id` only marks the viewer's own typed prices."""
    ids = list(product_ids)
    prices: dict[int, list[Price]] = {}
    for product_id, item in session.execute(
        select(Match.product_id, ShopItem)
        .join(ShopItem, ShopItem.id == Match.shop_item_id)
        .where(Match.product_id.in_(ids), Match.rejected.is_(False), ShopItem.in_stock)
    ):
        seen_on = managua_date(item.last_seen)
        if rule.counts(rule.LocalPrice(item.price_nio, seen_on), today):
            prices.setdefault(product_id, []).append(
                Price(
                    source=item.shop,
                    price_nio=money(item.price_nio),
                    seen_on=seen_on,
                    url=item.url,
                    shop_item_id=item.id,
                )
            )
    for typed in session.scalars(select(TypedPrice).where(TypedPrice.product_id.in_(ids))):
        seen_on = managua_date(typed.typed)
        if rule.counts(rule.LocalPrice(typed.price_nio, seen_on), today):
            prices.setdefault(typed.product_id, []).append(
                Price(
                    source=typed.seen_at,
                    price_nio=money(typed.price_nio),
                    seen_on=seen_on,
                    typed_price_id=typed.id,
                    mine=typed.account_id == viewer_id,
                )
            )
    for listed in prices.values():
        listed.sort(
            key=lambda p: (
                Decimal(p.price_nio),
                p.shop_item_id is None,
                p.shop_item_id or p.typed_price_id or 0,
            )
        )
    return prices


def own_sales(session: Session, product_ids: Iterable[int], account_id: int) -> dict[int, OwnSale]:
    """The seller's last sale of each product they have sold: the latest day, and of one day the
    last recorded. Only their own sales, never another seller's."""
    ids = list(product_ids)
    last: dict[int, OwnSale] = {}
    for product_id, sale in session.execute(
        select(Purchase.product_id, Sale)
        .join(Purchase, Purchase.id == Sale.purchase_id)
        .where(Purchase.account_id == account_id, Purchase.product_id.in_(ids))
        .order_by(Sale.sold_on, Sale.id)
    ):
        last[product_id] = OwnSale(price_nio=money(sale.price_nio), sold_on=sale.sold_on)
    return last


def answer_for(
    product: Product,
    deal: Deal,
    prices: list[Price],
    today: date,
    shared: rule.Settings,
    own_sale: OwnSale | None = None,
) -> rule.Answer | None:
    """The rule's answer for one product, or None while its weight is unknown."""
    weight, _ = weight_of(product)
    if weight is None and not product.is_phone:
        return None  # shipping cannot be known until someone gives a weight
    local = [rule.LocalPrice(Decimal(p.price_nio), p.seen_on) for p in prices]
    return rule.decide(
        deal.price_usd,
        weight or Decimal(0),
        product.is_phone,
        local,
        today,
        shared,
        own_sale_nio=Decimal(own_sale.price_nio) if own_sale is not None else None,
    )


def find_products(
    session: Session, now: datetime, money_usd: Decimal, viewer_id: int
) -> list[Find]:
    """What is worth buying now with `money_usd` to spend: Amazon price plus shipping at most
    that. The rule uses the shared settings as they are now."""
    shared = settings.load(session)
    today = managua_date(now)
    deals = live_deals(session, now)
    if not deals:
        return []
    prices = local_prices(session, deals, today, viewer_id)
    sold = own_sales(session, deals, viewer_id)

    finds = []
    for product in session.scalars(select(Product).where(Product.id.in_(set(prices) | set(sold)))):
        deal = deals[product.id]
        own_sale = sold.get(product.id)
        answer = answer_for(product, deal, prices.get(product.id, []), today, shared, own_sale)
        if (
            answer is None
            or answer.verdict is not rule.Verdict.BUY
            or answer.max_usd is None
            or answer.sell_nio is None
            or answer.profit_usd is None
        ):
            continue
        if deal.price_usd + answer.shipping_usd > money_usd:
            continue  # more than the seller has to spend
        weight, source = weight_of(product)
        finds.append(
            Find(
                product_id=product.id,
                name=product.name,
                amazon_usd=money(deal.price_usd),
                shipping_usd=money(answer.shipping_usd),
                weight_lb=money(weight) if weight is not None else None,
                weight_source=source,
                max_usd=money(answer.max_usd),
                sell_nio=money(answer.sell_nio),
                profit_usd=money(answer.profit_usd),
                deal_url=deal.url,
                deal_seen_at=deal.last_seen.astimezone(UTC),
                prices=prices.get(product.id, []),
                own_sale=own_sale,
            )
        )
    finds.sort(key=lambda f: (-Decimal(f.profit_usd), f.product_id))
    return finds


@router.get("/finds")
def get_finds(
    engine: Annotated[Engine, Depends(get_engine)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
    account: Annotated[SignedIn, Depends(current_account)],
) -> Finds:
    """Products to buy, with prices, maximum and profit, that the seller has the money for."""
    with Session(engine) as session:
        return Finds(items=find_products(session, clock(), account.money_usd, account.id))
