"""Initial Twiggy Genie commerce schema.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-23
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from app.models import Base

revision: str = "0001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Explicit dependency order; tables attach their own indexes and constraints.
TABLE_ORDER = [
    "allergens",
    "users",
    "user_profiles",
    "addresses",
    "user_allergens",
    "restaurants",
    "restaurant_hours",
    "dishes",
    "dish_allergens",
    "carts",
    "cart_items",
    "order_confirmations",
    "orders",
    "order_items",
    "order_status_history",
]


def upgrade() -> None:
    bind = op.get_bind()
    for name in TABLE_ORDER:
        Base.metadata.tables[name].create(bind, checkfirst=False)


def downgrade() -> None:
    bind = op.get_bind()
    for name in reversed(TABLE_ORDER):
        Base.metadata.tables[name].drop(bind, checkfirst=False)
