"""Vendor's database tables, all named `vendor_...` (decision 032 in the Vendor repo). Every change
here needs an Alembic migration in this repo.

Money is NUMERIC, never float. Dates are stored in UTC; a day a seller gives, such as the day of a
purchase, is a Managua date.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

# Fixed names for keys and indexes, so migrations can always find and drop them.
NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

USD = Numeric(10, 2)
NIO = Numeric(12, 2)
SHARE = Numeric(6, 4)  # a fraction: 0.2500 is 25%
RATE = Numeric(10, 4)  # córdobas per dollar


class UTCDateTime(TypeDecorator[datetime]):
    """A moment in time, always read back with its time zone. PostgreSQL keeps the zone itself;
    SQLite, which the tests use, drops it, and a moment without one could not be compared with
    the clock."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


WHEN = UTCDateTime()


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


class Product(Base):
    """One product, found by its matching key. Prices belong here, not to a deal, because deals
    expire and come back."""

    __tablename__ = "vendor_product"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(Text, unique=True)  # ProductKey.text
    name: Mapped[str] = mapped_column(Text)
    brand: Mapped[str] = mapped_column(String(50))
    category: Mapped[str | None] = mapped_column(String(30))  # the kind the title says, if any
    is_phone: Mapped[bool] = mapped_column(Boolean)
    weight_lb: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    weight_source: Mapped[str | None] = mapped_column(String(20))
    created: Mapped[datetime] = mapped_column(WHEN)


class Deal(Base):
    """An Amazon deal read from DealNews. Its link says which deal it is."""

    __tablename__ = "vendor_deal"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("vendor_product.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(Text)
    price_usd: Mapped[Decimal] = mapped_column(USD)
    usual_usd: Mapped[Decimal | None] = mapped_column(USD)
    url: Mapped[str] = mapped_column(String(1000), unique=True)
    image_url: Mapped[str | None] = mapped_column(String(1000))
    posted: Mapped[datetime] = mapped_column(WHEN)
    ends: Mapped[datetime | None] = mapped_column(WHEN)
    last_seen: Mapped[datetime] = mapped_column(WHEN)


class ShopItem(Base):
    """A product version on sale at Siman or Walmart, with its last price read."""

    __tablename__ = "vendor_shop_item"
    __table_args__ = (
        UniqueConstraint("shop", "shop_product_id", "title", name="uq_vendor_shop_item"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shop: Mapped[str] = mapped_column(String(30))
    shop_product_id: Mapped[str] = mapped_column(String(50))
    title: Mapped[str] = mapped_column(String(500))
    price_nio: Mapped[Decimal] = mapped_column(NIO)
    in_stock: Mapped[bool] = mapped_column(Boolean)
    url: Mapped[str] = mapped_column(String(1000))
    last_seen: Mapped[datetime] = mapped_column(WHEN)


class Match(Base):
    """A product and a shop item with the same key. A rejected match stays, so it never returns."""

    __tablename__ = "vendor_match"
    __table_args__ = (UniqueConstraint("product_id", "shop_item_id", name="uq_vendor_match"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("vendor_product.id", ondelete="CASCADE"), index=True
    )
    shop_item_id: Mapped[int] = mapped_column(
        ForeignKey("vendor_shop_item.id", ondelete="CASCADE"), index=True
    )
    rejected: Mapped[bool] = mapped_column(Boolean, default=False)


class SourceRun(Base):
    """What happened when the search read one site. `ended` is empty while it runs."""

    __tablename__ = "vendor_source_run"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    site: Mapped[str] = mapped_column(String(30), index=True)
    started: Mapped[datetime] = mapped_column(WHEN)
    ended: Mapped[datetime | None] = mapped_column(WHEN)
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    count: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(Text, default="")


class Account(Base):
    """A seller. The admin creates accounts; the first admin comes from `python run.py admin`.
    Usernames are kept as typed but are unique and matched without regard to capitals.
    `money_usd` is what the seller has to spend; it starts at $100."""

    __tablename__ = "vendor_account"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(50))
    password_hash: Mapped[str] = mapped_column(Text)  # Argon2, with its own salt
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    money_usd: Mapped[Decimal] = mapped_column(USD, server_default=text("100"))
    # The lockout: wrong passwords since `first_failed_at`, and the end of a lock.
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    first_failed_at: Mapped[datetime | None] = mapped_column(WHEN)
    locked_until: Mapped[datetime | None] = mapped_column(WHEN)
    created: Mapped[datetime] = mapped_column(WHEN)


# "Ana" and "ana" are one account (decision 018).
Index("uq_vendor_account_username_lower", func.lower(Account.username), unique=True)


class LoginSession(Base):
    """A logged-in browser. Only the SHA-256 of its token is kept, so a copy of the database
    cannot be used to log in."""

    __tablename__ = "vendor_session"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("vendor_account.id", ondelete="CASCADE"), index=True
    )
    expires: Mapped[datetime] = mapped_column(WHEN)


class RuleSettings(Base):
    """The shared numbers of the buying rule. Exactly one row, id 1, which the migration adds; only
    the admin changes it. Shares are fractions: 0.25 is 25%."""

    __tablename__ = "vendor_settings"
    __table_args__ = (CheckConstraint("id = 1", name="one_row"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shipping_per_lb: Mapped[Decimal] = mapped_column(USD)
    phone_shipping: Mapped[Decimal] = mapped_column(USD)
    profit_share: Mapped[Decimal] = mapped_column(SHARE)
    min_profit: Mapped[Decimal] = mapped_column(USD)
    under_cheapest: Mapped[Decimal] = mapped_column(SHARE)
    sale_cost: Mapped[Decimal] = mapped_column(USD)
    nio_per_usd: Mapped[Decimal] = mapped_column(RATE)


# Where a seller saw a price they typed. The screen turns each into Spanish.
TYPED_WHERE = ("marketplace", "encuentra24", "other_shop")


class TypedPrice(Base):
    """A local price a seller typed by hand, for a new product. It belongs to the product, so it
    outlives the deal, and counts for everyone for 30 days. Everyone sees it; nobody sees who typed
    it. The account is kept only so its owner can delete it."""

    __tablename__ = "vendor_typed_price"
    __table_args__ = (
        CheckConstraint("price_nio > 0", name="price_above_zero"),
        CheckConstraint(
            "seen_at IN ('marketplace', 'encuentra24', 'other_shop')", name="known_place"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("vendor_product.id", ondelete="CASCADE"), index=True
    )
    price_nio: Mapped[Decimal] = mapped_column(NIO)
    seen_at: Mapped[str] = mapped_column(String(20))  # one of TYPED_WHERE
    typed: Mapped[datetime] = mapped_column(WHEN)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("vendor_account.id", ondelete="CASCADE"), index=True
    )


class Purchase(Base):
    """Units of a product a seller bought. Money is per unit. Shipping and the expected profit are
    worked out with the rule when it is recorded and kept, so later changes to the settings or the
    prices never rewrite them. The expected profit is empty if no local price counted then. Only
    its owner sees it."""

    __tablename__ = "vendor_purchase"
    __table_args__ = (
        CheckConstraint("quantity BETWEEN 1 AND 99", name="quantity_1_to_99"),
        CheckConstraint("paid_usd > 0", name="paid_above_zero"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("vendor_account.id", ondelete="CASCADE"), index=True
    )
    product_id: Mapped[int] = mapped_column(ForeignKey("vendor_product.id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    paid_usd: Mapped[Decimal] = mapped_column(USD)
    shipping_usd: Mapped[Decimal] = mapped_column(USD)
    expected_profit_usd: Mapped[Decimal | None] = mapped_column(USD)
    bought_on: Mapped[date] = mapped_column(Date)


class Sale(Base):
    """One unit of a purchase, sold. The exchange rate and the cost of making a sale are copied
    from the settings when it is recorded, so its real profit never changes afterwards."""

    __tablename__ = "vendor_sale"
    __table_args__ = (CheckConstraint("price_nio > 0", name="price_above_zero"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    purchase_id: Mapped[int] = mapped_column(
        ForeignKey("vendor_purchase.id", ondelete="CASCADE"), index=True
    )
    price_nio: Mapped[Decimal] = mapped_column(NIO)
    nio_per_usd: Mapped[Decimal] = mapped_column(RATE)
    sale_cost_usd: Mapped[Decimal] = mapped_column(USD)
    sold_on: Mapped[date] = mapped_column(Date)
