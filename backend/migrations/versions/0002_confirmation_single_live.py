"""Enforce a single live confirmation per cart to prevent double placement.

Revision ID: 0002_confirmation_single_live
Revises: 0001_initial
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0002_confirmation_single_live"
down_revision: Union[str, None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "uq_confirmations_one_live_per_cart",
        "order_confirmations",
        ["cart_id"],
        unique=True,
        postgresql_where="consumed_at IS NULL AND invalidated_at IS NULL",
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index(
        "uq_confirmations_one_live_per_cart",
        table_name="order_confirmations",
        if_exists=True,
    )
