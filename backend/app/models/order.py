"""Order confirmation, order, order item snapshots, and status history."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import OrderStatus


class OrderConfirmation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Persisted, expiring, user-bound, cart-snapshot-bound one-time authorization."""

    __tablename__ = "order_confirmations"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    cart_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("carts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    cart_snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    subtotal_inr: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    delivery_fee_inr: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    total_inr: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    requires_high_value_ack: Mapped[bool] = mapped_column(Boolean, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_confirmations_user_expires", "user_id", "expires_at"),
        Index(
            "uq_confirmations_one_live_per_cart",
            "cart_id",
            unique=True,
            postgresql_where=text("consumed_at IS NULL AND invalidated_at IS NULL"),
        ),
        CheckConstraint("subtotal_inr >= 0", name="subtotal_non_negative"),
        CheckConstraint("delivery_fee_inr >= 0", name="delivery_fee_non_negative"),
        CheckConstraint("total_inr >= 0", name="total_non_negative"),
    )


class Order(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "orders"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    restaurant_id: Mapped[str] = mapped_column(
        ForeignKey("restaurants.id", ondelete="RESTRICT"), nullable=False
    )
    # No circular FK: confirmations do not reference orders.
    confirmation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("order_confirmations.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )
    status: Mapped[OrderStatus] = mapped_column(
        String(24), nullable=False, default=OrderStatus.PLACED, server_default="PLACED"
    )
    subtotal_inr: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    delivery_fee_inr: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    total_inr: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    eta_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    high_value_acknowledged: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    delivery_address_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    placed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    items: Mapped[list[OrderItem]] = relationship(
        back_populates="order", cascade="all, delete-orphan"
    )
    status_history: Mapped[list[OrderStatusHistory]] = relationship(
        back_populates="order", cascade="all, delete-orphan"
    )
    restaurant: Mapped["Restaurant"] = relationship()
    confirmation: Mapped[OrderConfirmation] = relationship()

    __table_args__ = (
        Index("ix_orders_user_placed", "user_id", "placed_at"),
        CheckConstraint("subtotal_inr >= 0", name="subtotal_non_negative"),
        CheckConstraint("delivery_fee_inr >= 0", name="delivery_fee_non_negative"),
        CheckConstraint("total_inr >= 0", name="total_non_negative"),
        CheckConstraint(
            "status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')",
            name="status_allowed",
        ),
    )


class OrderItem(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "order_items"

    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dish_id: Mapped[str] = mapped_column(String(8), nullable=False)
    dish_name: Mapped[str] = mapped_column(String(255), nullable=False)
    veg_type: Mapped[str] = mapped_column(String(8), nullable=False)
    jain_friendly: Mapped[bool] = mapped_column(Boolean, nullable=False)
    allergens_snapshot: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    allergens_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    unit_price_inr: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    line_total_inr: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)

    order: Mapped[Order] = relationship(back_populates="items")

    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price_inr >= 0", name="unit_price_non_negative"),
        CheckConstraint("line_total_inr >= 0", name="line_total_non_negative"),
        CheckConstraint("line_total_inr = unit_price_inr * quantity", name="line_total_matches"),
    )


class OrderStatusHistory(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "order_status_history"

    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    from_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    to_status: Mapped[str] = mapped_column(String(24), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)

    order: Mapped[Order] = relationship(back_populates="status_history")
