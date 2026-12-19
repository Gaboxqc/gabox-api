"""The buying rule from requirements.md. The only place it exists.

Pure functions: no database, no network. Money is Decimal at full precision until the end,
where only the results are rounded to cents.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from enum import StrEnum

CENT = Decimal("0.01")
MAX_PRICE_AGE = timedelta(days=30)


@dataclass(frozen=True)
class Settings:
    """The shared numbers of the rule. The app reads them from the `settings` table, which the
    admin edits; these defaults are the numbers confirmed in requirements.md."""

    shipping_per_lb: Decimal = Decimal("7")
    phone_shipping: Decimal = Decimal("35")
    profit_share: Decimal = Decimal("0.25")
    min_profit: Decimal = Decimal("15")
    under_cheapest: Decimal = Decimal("0.08")
    sale_cost: Decimal = Decimal("3")
    nio_per_usd: Decimal = Decimal("36.6243")


DEFAULT_SETTINGS = Settings()


class Verdict(StrEnum):
    BUY = "buy"
    SKIP = "skip"
    PRICE_NEEDED = "price_needed"


@dataclass(frozen=True)
class LocalPrice:
    price_nio: Decimal
    seen_on: date
    is_new: bool = True


@dataclass(frozen=True)
class Answer:
    verdict: Verdict
    shipping_usd: Decimal
    max_usd: Decimal | None = None
    sell_nio: Decimal | None = None
    profit_usd: Decimal | None = None


def shipping(weight_lb: Decimal, is_phone: bool, settings: Settings = DEFAULT_SETTINGS) -> Decimal:
    """$7 per lb of exact weight, or a flat $35 for any phone."""
    if is_phone:
        return settings.phone_shipping.quantize(CENT, ROUND_HALF_UP)
    return (weight_lb * settings.shipping_per_lb).quantize(CENT, ROUND_HALF_UP)


def counts(price: LocalPrice, today: date) -> bool:
    """A local price counts if it is for a new product and is 30 days old or less."""
    return price.is_new and today - price.seen_on <= MAX_PRICE_AGE


def selling_price(
    local_prices: Iterable[LocalPrice],
    today: date,
    settings: Settings = DEFAULT_SETTINGS,
    own_sale_nio: Decimal | None = None,
) -> Decimal | None:
    """What the seller can sell for in córdobas, not rounded: their own last sale as it is, or else
    8% under the cheapest local price that counts. None when there is neither."""
    if own_sale_nio is not None:
        return own_sale_nio
    counted = [p.price_nio for p in local_prices if counts(p, today)]
    if not counted:
        return None
    return min(counted) * (1 - settings.under_cheapest)


def decide(
    amazon_usd: Decimal,
    weight_lb: Decimal,
    is_phone: bool,
    local_prices: Iterable[LocalPrice],
    today: date,
    settings: Settings = DEFAULT_SETTINGS,
    own_sale_nio: Decimal | None = None,
) -> Answer:
    """Buy, Skip or Price needed for one product, with its maximum and profit.

    `own_sale_nio` is the seller's own last sale price of the product, if they have sold it. It
    replaces every local price for them and is the selling price as it is: the 8% under the
    cheapest is for beating other sellers, and this price really happened (decision 028)."""
    ship = shipping(weight_lb, is_phone, settings)
    sell_nio = selling_price(local_prices, today, settings, own_sale_nio)
    if sell_nio is None:
        return Answer(Verdict.PRICE_NEEDED, ship)
    sell_usd = sell_nio / settings.nio_per_usd
    by_share = (sell_usd - settings.sale_cost) / (1 + settings.profit_share)
    by_minimum = sell_usd - settings.sale_cost - settings.min_profit
    # Rounded down, so a price a fraction of a cent over the real limit is never a Buy.
    max_usd = (min(by_share, by_minimum) - ship).quantize(CENT, ROUND_FLOOR)
    profit_usd = (sell_usd - settings.sale_cost - ship - amazon_usd).quantize(CENT, ROUND_HALF_UP)

    return Answer(
        verdict=Verdict.BUY if amazon_usd <= max_usd else Verdict.SKIP,
        shipping_usd=ship,
        max_usd=max_usd,
        sell_nio=sell_nio.quantize(CENT, ROUND_HALF_UP),
        profit_usd=profit_usd,
    )


def price_needed(
    amazon_usd: Decimal,
    weight_lb: Decimal,
    is_phone: bool,
    settings: Settings = DEFAULT_SETTINGS,
) -> Decimal:
    """The lowest local price in córdobas, to the cent, that makes this product a Buy. It is
    `decide` worked backwards: the selling price must cover both the share and the minimum."""
    cost = amazon_usd + shipping(weight_lb, is_phone, settings)
    sell_usd = max(
        cost * (1 + settings.profit_share) + settings.sale_cost,
        cost + settings.sale_cost + settings.min_profit,
    )
    needed = (sell_usd * settings.nio_per_usd / (1 - settings.under_cheapest)).quantize(
        CENT, ROUND_CEILING
    )
    # Rounded up, so it is always enough; the check guards the last digit of a long division.
    while (
        decide(
            amazon_usd, weight_lb, is_phone, [LocalPrice(needed, date.min)], date.min, settings
        ).verdict
        is not Verdict.BUY
    ):
        needed += CENT
    return needed


def real_profit(
    price_nio: Decimal,
    nio_per_usd: Decimal,
    sale_cost_usd: Decimal,
    shipping_usd: Decimal,
    paid_usd: Decimal,
) -> Decimal:
    """What one sold unit really earned, in dollars: the same sum as the expected profit in
    `decide`, with the real selling price and the price really paid."""
    return (price_nio / nio_per_usd - sale_cost_usd - shipping_usd - paid_usd).quantize(
        CENT, ROUND_HALF_UP
    )
