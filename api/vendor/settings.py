"""The shared settings of the buying rule: one row in the `settings` table, read by everyone and
changed only by the admin (task 18). `rule.py` stays pure: it gets them as a `rule.Settings`."""

from dataclasses import asdict, fields, replace
from decimal import Decimal

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from api.vendor import rule
from api.vendor.models import RuleSettings

# What each setting may be, as (lowest, highest, decimal places). The highest values are far
# beyond any real use but keep a typing slip, such as 700 for 7, from going unnoticed for long.
LIMITS: dict[str, tuple[Decimal, Decimal, int]] = {
    "shipping_per_lb": (Decimal(0), Decimal(100), 2),
    "phone_shipping": (Decimal(0), Decimal(1000), 2),
    "profit_share": (Decimal(0), Decimal(5), 4),  # 0% to 500%
    "min_profit": (Decimal(0), Decimal(10000), 2),
    "under_cheapest": (Decimal(0), Decimal("0.99"), 4),  # 0% to 99%
    "sale_cost": (Decimal(0), Decimal(1000), 2),
    "nio_per_usd": (Decimal("0.0001"), Decimal(1000), 4),
}
NAMES = [field.name for field in fields(rule.Settings)]


class SettingError(ValueError):
    """A setting outside its limits. `name` says which one."""

    def __init__(self, name: str) -> None:
        low, high, places = LIMITS[name]
        super().__init__(f"{name} must be from {low} to {high}, with at most {places} decimals.")
        self.name = name


def check(settings: rule.Settings) -> None:
    """Raise SettingError for the first number outside its limits."""
    for name in NAMES:
        value: Decimal = getattr(settings, name)
        low, high, places = LIMITS[name]
        fits = value.is_finite() and value == value.quantize(Decimal(1).scaleb(-places))
        if not fits or not low <= value <= high:
            raise SettingError(name)


def load(session: Session) -> rule.Settings:
    """The settings as they are now. The migration adds the row; the defaults are only a guard."""
    row = session.get(RuleSettings, 1)
    if row is None:
        return rule.DEFAULT_SETTINGS
    return rule.Settings(**{name: getattr(row, name) for name in NAMES})


def change(engine: Engine, changes: dict[str, Decimal]) -> rule.Settings:
    """Change some settings. All are checked first, so a refused change saves nothing."""
    with Session(engine) as session:
        row = session.get(RuleSettings, 1, with_for_update=True)
        current = load(session)
        new = replace(current, **changes)
        check(new)
        if row is None:
            session.add(RuleSettings(id=1, **asdict(new)))
        else:
            for name, value in asdict(new).items():
                setattr(row, name, value)
        session.commit()
        return new
