"""Estimated weights, for products nobody has weighed yet. Pure: no database, no network.

One estimate per kind of product (the kinds `matching.py` reads from titles), in pounds, boxed.
They lean high on purpose: a weight guessed too high only hides a find, while one guessed too low
undercounts shipping and costs money. TVs vary too much to guess, and phones pay a flat fee, so
neither has one. A weight a seller types (task 21) always wins over these. See decision 015.
"""

from decimal import Decimal

ESTIMATES: dict[str, Decimal] = {
    "earbuds": Decimal("0.50"),
    "watch": Decimal("0.75"),
    "controller": Decimal("1.00"),
    "headphones": Decimal("1.50"),
    "speaker": Decimal("2.00"),
    "tablet": Decimal("2.00"),
    "laptop": Decimal("6.00"),
    "soundbar": Decimal("8.00"),
    "console": Decimal("10.00"),
}

ESTIMATE = "estimate"


def estimate(kind: str | None) -> Decimal | None:
    """The estimated weight for this kind of product, or None if there is no safe guess."""
    return ESTIMATES.get(kind) if kind else None
