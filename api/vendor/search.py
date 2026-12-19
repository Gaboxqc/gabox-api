"""Saving what the search engine read, and matching deals with shop products.

The engine on Render reads the sites; this module only saves (decision 032 in the
Vendor repo). One search is:

1. `start`: decide which sites are due and open a `vendor_source_run` row for each.
   Shops are read about once a day, DealNews on every search, and a search starts
   only if the last one started 2 hours ago or more.
2. `finish`: one call per site, with what it read or why it failed. A site that
   failed, or read zero products, is recorded as failed and its saved rows stay
   exactly as they were. A good read is saved, then everything is matched again.

Buy or Skip is never saved here; it depends on the seller and is worked out on
each request. Plain SQL only, so the tests can run it on SQLite.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from api.vendor.matching import OFFER, ProductKey, product_key, same_product
from api.vendor.models import Deal, Match, Product, RuleSettings, ShopItem, SourceRun
from api.vendor.sites import DEALNEWS, SHOPS

log = logging.getLogger(__name__)

# The scheduler calls twice, 3 minutes apart, the first call only to wake the engine. Searches
# run 3 times a day, so anything under a few hours keeps the second call from starting another.
SEARCH_EVERY = timedelta(hours=2)
# Shop prices are read once a day. A little under 24 hours, so a run that starts a few minutes
# earlier than yesterday's still reads them.
SHOPS_EVERY = timedelta(hours=20)
NEVER_FINISHED = "the search engine never sent this site's result"


@dataclass(frozen=True)
class ReadDeal:
    title: str
    price_usd: Decimal
    usual_usd: Decimal | None
    posted: datetime
    ends: datetime | None
    url: str
    image_url: str | None


@dataclass(frozen=True)
class ReadShopItem:
    product_id: str
    title: str
    price_nio: Decimal
    url: str


class RunClosed(Exception):
    """The run already has its result, so a second one is refused."""


def start(session: Session, now: datetime) -> list[SourceRun] | None:
    """Open a run for each site that is due, or return None if a search is not due yet.

    The settings row is locked first, so two calls at once take turns and only one of them
    starts a search. Runs a previous search left open are closed as failed: their sites keep
    their saved prices."""
    session.get(RuleSettings, 1, with_for_update=True)
    last = session.scalar(select(func.max(SourceRun.started)))
    if last is not None and now - last < SEARCH_EVERY:
        session.rollback()
        return None
    session.execute(
        update(SourceRun)
        .where(SourceRun.ended.is_(None))
        .values(ended=now, ok=False, message=NEVER_FINISHED)
    )
    sites = [shop for shop in SHOPS if _shop_is_due(session, shop, now)] + [DEALNEWS]
    runs = [SourceRun(site=site, started=now, ok=False, count=0, message="") for site in sites]
    session.add_all(runs)
    session.commit()
    return runs


def _shop_is_due(session: Session, site: str, now: datetime) -> bool:
    last_good = session.scalar(
        select(func.max(SourceRun.started)).where(SourceRun.site == site, SourceRun.ok)
    )
    return last_good is None or now - last_good >= SHOPS_EVERY


def fail(session: Session, run: SourceRun, message: str, now: datetime) -> None:
    """Record that the site failed. Nothing else changes."""
    _check_open(run)
    log.warning("%s failed, its saved prices are kept: %s", run.site, message)
    run.ended, run.ok, run.count, run.message = now, False, 0, message[:2000]
    session.commit()


def finish_shop(
    session: Session, run: SourceRun, items: Sequence[ReadShopItem], now: datetime
) -> None:
    """Save a shop's read, then match. Zero items counts as a failure."""
    _check_open(run)
    if not items:
        fail(session, run, "answered with zero products", now)
        return
    message = _save_shop_items(session, run.site, items, run.started)
    _done(session, run, len(items), message, now)


def finish_deals(
    session: Session, run: SourceRun, deals: Sequence[ReadDeal], now: datetime
) -> None:
    """Save DealNews' read, then match. Zero deals counts as a failure."""
    _check_open(run)
    if not deals:
        fail(session, run, "answered with zero products", now)
        return
    message = _save_deals(session, deals, run.started)
    _done(session, run, len(deals), message, now)


def _check_open(run: SourceRun) -> None:
    if run.ended is not None:
        raise RunClosed(f"{run.site} already has its result.")


def _done(session: Session, run: SourceRun, count: int, message: str, now: datetime) -> None:
    session.flush()
    _match(session)
    run.ended, run.ok, run.count, run.message = now, True, count, message
    session.commit()


def _save_shop_items(
    session: Session, site: str, items: Sequence[ReadShopItem], seen: datetime
) -> str:
    """Save every item read, and mark the shop's other items out of stock. Nothing is deleted."""
    saved = {
        (row.shop_product_id, row.title): row
        for row in session.scalars(select(ShopItem).where(ShopItem.shop == site))
    }
    for item in items:
        row = saved.get((item.product_id, item.title))
        if row is None:
            row = ShopItem(shop=site, shop_product_id=item.product_id, title=item.title)
            session.add(row)
            saved[(item.product_id, item.title)] = row
        row.price_nio, row.in_stock, row.url, row.last_seen = item.price_nio, True, item.url, seen
    session.flush()
    gone = session.execute(
        update(ShopItem)
        .where(ShopItem.shop == site, ShopItem.in_stock, ShopItem.last_seen < seen)
        .values(in_stock=False)
    ).rowcount
    return f"{gone} no longer in stock" if gone else ""


def _save_deals(session: Session, deals: Sequence[ReadDeal], seen: datetime) -> str:
    """Save every deal whose title gives a product key, under the product with that key."""
    keyed = [(deal, product_key(deal.title)) for deal in deals]
    without_key = sum(1 for _, key in keyed if key is None)
    products = {
        product.key: product
        for product in session.scalars(
            select(Product).where(Product.key.in_({key.text for _, key in keyed if key}))
        )
    }
    saved = {
        deal.url: deal
        for deal in session.scalars(select(Deal).where(Deal.url.in_({d.url for d in deals})))
    }
    for deal, key in keyed:
        if key is None:
            continue  # it could never match anything, and nobody can price it
        product = products.get(key.text)
        if product is None:
            product = Product(
                key=key.text,
                name=OFFER.sub("", deal.title).strip() or deal.title,
                brand=key.brand,
                category=key.kind,
                is_phone=key.is_phone,
                created=seen,
            )
            session.add(product)
            session.flush()
            products[key.text] = product
        row = saved.get(deal.url)
        if row is None:
            row = Deal(url=deal.url)
            session.add(row)
            saved[deal.url] = row
        row.product_id, row.title = product.id, deal.title
        row.price_usd, row.usual_usd = deal.price_usd, deal.usual_usd
        row.image_url, row.posted, row.ends = deal.image_url, deal.posted, deal.ends
        row.last_seen = seen
    return f"{without_key} without a product key" if without_key else ""


def _stored_key(product: Product) -> ProductKey:
    brand, model, version, storage, size = product.key.split("|")
    return ProductKey(brand, model, version, storage or None, size or None, product.category)


def _match(session: Session) -> None:
    """Add a match for each product and shop item with the same key, and drop matches that no
    longer hold. A rejected match is never touched, so it never comes back."""
    items_by_key: dict[str, list[tuple[int, ProductKey]]] = {}
    for item_id, title in session.execute(select(ShopItem.id, ShopItem.title)):
        key = product_key(title)
        if key is not None:
            items_by_key.setdefault(key.text, []).append((item_id, key))
    wanted = set()
    for product in session.scalars(select(Product)):
        product_key_ = _stored_key(product)
        for item_id, item_key in items_by_key.get(product.key, []):
            if same_product(product_key_, item_key):
                wanted.add((product.id, item_id))

    existing = {(m.product_id, m.shop_item_id): m.rejected for m in session.scalars(select(Match))}
    for product_id, item_id in wanted - existing.keys():
        session.add(Match(product_id=product_id, shop_item_id=item_id, rejected=False))
    for product_id, item_id in existing.keys() - wanted:
        if not existing[(product_id, item_id)]:
            session.execute(
                delete(Match).where(Match.product_id == product_id, Match.shop_item_id == item_id)
            )
