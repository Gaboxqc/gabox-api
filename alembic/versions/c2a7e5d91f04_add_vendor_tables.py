"""Add Vendor's tables

Revision ID: c2a7e5d91f04
Revises: b4d1e7a2c903
Create Date: 2026-12-18 22:15:00.000000

Vendor moves its data here from its own database (decision 032 in the Vendor
repo). Every table is new and named vendor_..., so nothing existing changes.
The one settings row gets the buying rule's confirmed numbers, as Vendor's own
migration did; the one-time copy then overwrites them with the live ones.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c2a7e5d91f04"
down_revision: str | Sequence[str] | None = "b4d1e7a2c903"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "vendor_sale",
    "vendor_purchase",
    "vendor_typed_price",
    "vendor_session",
    "vendor_match",
    "vendor_deal",
    "vendor_source_run",
    "vendor_shop_item",
    "vendor_settings",
    "vendor_product",
    "vendor_account",
)


def upgrade() -> None:
    op.create_table('vendor_account',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('username', sa.String(length=50), nullable=False),
    sa.Column('password_hash', sa.Text(), nullable=False),
    sa.Column('is_admin', sa.Boolean(), nullable=False),
    sa.Column('disabled', sa.Boolean(), nullable=False),
    sa.Column('money_usd', sa.Numeric(precision=10, scale=2), server_default=sa.text('100'), nullable=False),
    sa.Column('failed_logins', sa.Integer(), nullable=False),
    sa.Column('first_failed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('locked_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_vendor_account'))
    )
    op.create_index('uq_vendor_account_username_lower', 'vendor_account', [sa.literal_column('lower(username)')], unique=True)
    op.create_table('vendor_product',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('key', sa.Text(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('brand', sa.String(length=50), nullable=False),
    sa.Column('category', sa.String(length=30), nullable=True),
    sa.Column('is_phone', sa.Boolean(), nullable=False),
    sa.Column('weight_lb', sa.Numeric(precision=6, scale=2), nullable=True),
    sa.Column('weight_source', sa.String(length=20), nullable=True),
    sa.Column('created', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_vendor_product')),
    sa.UniqueConstraint('key', name=op.f('uq_vendor_product_key'))
    )
    op.create_table('vendor_settings',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('shipping_per_lb', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('phone_shipping', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('profit_share', sa.Numeric(precision=6, scale=4), nullable=False),
    sa.Column('min_profit', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('under_cheapest', sa.Numeric(precision=6, scale=4), nullable=False),
    sa.Column('sale_cost', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('nio_per_usd', sa.Numeric(precision=10, scale=4), nullable=False),
    sa.CheckConstraint('id = 1', name=op.f('ck_vendor_settings_one_row')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_vendor_settings'))
    )
    op.create_table('vendor_shop_item',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('shop', sa.String(length=30), nullable=False),
    sa.Column('shop_product_id', sa.String(length=50), nullable=False),
    sa.Column('title', sa.String(length=500), nullable=False),
    sa.Column('price_nio', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('in_stock', sa.Boolean(), nullable=False),
    sa.Column('url', sa.String(length=1000), nullable=False),
    sa.Column('last_seen', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_vendor_shop_item')),
    sa.UniqueConstraint('shop', 'shop_product_id', 'title', name='uq_vendor_shop_item')
    )
    op.create_table('vendor_source_run',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('site', sa.String(length=30), nullable=False),
    sa.Column('started', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ended', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ok', sa.Boolean(), nullable=False),
    sa.Column('count', sa.Integer(), nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_vendor_source_run'))
    )
    op.create_index(op.f('ix_vendor_source_run_site'), 'vendor_source_run', ['site'], unique=False)
    op.create_table('vendor_deal',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('price_usd', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('usual_usd', sa.Numeric(precision=10, scale=2), nullable=True),
    sa.Column('url', sa.String(length=1000), nullable=False),
    sa.Column('image_url', sa.String(length=1000), nullable=True),
    sa.Column('posted', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ends', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_seen', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['product_id'], ['vendor_product.id'], name=op.f('fk_vendor_deal_product_id_vendor_product'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_vendor_deal')),
    sa.UniqueConstraint('url', name=op.f('uq_vendor_deal_url'))
    )
    op.create_index(op.f('ix_vendor_deal_product_id'), 'vendor_deal', ['product_id'], unique=False)
    op.create_table('vendor_match',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('shop_item_id', sa.Integer(), nullable=False),
    sa.Column('rejected', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['product_id'], ['vendor_product.id'], name=op.f('fk_vendor_match_product_id_vendor_product'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['shop_item_id'], ['vendor_shop_item.id'], name=op.f('fk_vendor_match_shop_item_id_vendor_shop_item'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_vendor_match')),
    sa.UniqueConstraint('product_id', 'shop_item_id', name='uq_vendor_match')
    )
    op.create_index(op.f('ix_vendor_match_product_id'), 'vendor_match', ['product_id'], unique=False)
    op.create_index(op.f('ix_vendor_match_shop_item_id'), 'vendor_match', ['shop_item_id'], unique=False)
    op.create_table('vendor_purchase',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('account_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('quantity', sa.Integer(), nullable=False),
    sa.Column('paid_usd', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('shipping_usd', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('expected_profit_usd', sa.Numeric(precision=10, scale=2), nullable=True),
    sa.Column('bought_on', sa.Date(), nullable=False),
    sa.CheckConstraint('paid_usd > 0', name=op.f('ck_vendor_purchase_paid_above_zero')),
    sa.CheckConstraint('quantity BETWEEN 1 AND 99', name=op.f('ck_vendor_purchase_quantity_1_to_99')),
    sa.ForeignKeyConstraint(['account_id'], ['vendor_account.id'], name=op.f('fk_vendor_purchase_account_id_vendor_account'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['product_id'], ['vendor_product.id'], name=op.f('fk_vendor_purchase_product_id_vendor_product')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_vendor_purchase'))
    )
    op.create_index(op.f('ix_vendor_purchase_account_id'), 'vendor_purchase', ['account_id'], unique=False)
    op.create_index(op.f('ix_vendor_purchase_product_id'), 'vendor_purchase', ['product_id'], unique=False)
    op.create_table('vendor_session',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('account_id', sa.Integer(), nullable=False),
    sa.Column('expires', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['account_id'], ['vendor_account.id'], name=op.f('fk_vendor_session_account_id_vendor_account'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_vendor_session')),
    sa.UniqueConstraint('token_hash', name=op.f('uq_vendor_session_token_hash'))
    )
    op.create_index(op.f('ix_vendor_session_account_id'), 'vendor_session', ['account_id'], unique=False)
    op.create_table('vendor_typed_price',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('price_nio', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('seen_at', sa.String(length=20), nullable=False),
    sa.Column('typed', sa.DateTime(timezone=True), nullable=False),
    sa.Column('account_id', sa.Integer(), nullable=False),
    sa.CheckConstraint("seen_at IN ('marketplace', 'encuentra24', 'other_shop')", name=op.f('ck_vendor_typed_price_known_place')),
    sa.CheckConstraint('price_nio > 0', name=op.f('ck_vendor_typed_price_price_above_zero')),
    sa.ForeignKeyConstraint(['account_id'], ['vendor_account.id'], name=op.f('fk_vendor_typed_price_account_id_vendor_account'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['product_id'], ['vendor_product.id'], name=op.f('fk_vendor_typed_price_product_id_vendor_product'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_vendor_typed_price'))
    )
    op.create_index(op.f('ix_vendor_typed_price_account_id'), 'vendor_typed_price', ['account_id'], unique=False)
    op.create_index(op.f('ix_vendor_typed_price_product_id'), 'vendor_typed_price', ['product_id'], unique=False)
    op.create_table('vendor_sale',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('purchase_id', sa.Integer(), nullable=False),
    sa.Column('price_nio', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('nio_per_usd', sa.Numeric(precision=10, scale=4), nullable=False),
    sa.Column('sale_cost_usd', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('sold_on', sa.Date(), nullable=False),
    sa.CheckConstraint('price_nio > 0', name=op.f('ck_vendor_sale_price_above_zero')),
    sa.ForeignKeyConstraint(['purchase_id'], ['vendor_purchase.id'], name=op.f('fk_vendor_sale_purchase_id_vendor_purchase'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_vendor_sale'))
    )
    op.create_index(op.f('ix_vendor_sale_purchase_id'), 'vendor_sale', ['purchase_id'], unique=False)
    op.execute(
        "INSERT INTO vendor_settings (id, shipping_per_lb, phone_shipping, profit_share,"
        " min_profit, under_cheapest, sale_cost, nio_per_usd)"
        " VALUES (1, 7, 35, 0.25, 15, 0.08, 3, 36.6243)"
    )


def downgrade() -> None:
    # Dropping a table drops its indexes and keys with it.
    for table in TABLES:
        op.drop_table(table)
