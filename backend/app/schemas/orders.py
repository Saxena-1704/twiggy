"""Order preview, placement, tracking, and cancellation schemas."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from app.schemas.cart import CartItemInfo
from app.schemas.common import APIModel


class OrderPreviewResponse(APIModel):
    confirmation_id: UUID
    expires_at: datetime
    cart_id: UUID
    restaurant_id: str
    restaurant_name: str
    items: list[CartItemInfo]
    subtotal_inr: Decimal
    delivery_fee_inr: Decimal
    total_inr: Decimal
    requires_high_value_ack: bool
    threshold_inr: Decimal
    snapshot_hash: str
    eta_minutes: int | None
    travel_unknown: bool
    preview: str


class PlaceOrderRequest(APIModel):
    confirmation_id: UUID
    high_value_acknowledged: bool = False


class OrderItemSnapshot(APIModel):
    dish_id: str
    dish_name: str
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    allergens_complete: bool
    unit_price_inr: Decimal
    quantity: int
    line_total_inr: Decimal


class StatusHistoryEntry(APIModel):
    from_status: str | None
    to_status: str
    changed_at: datetime
    note: str | None


class OrderResponse(APIModel):
    id: UUID
    user_id: UUID
    restaurant_id: str
    restaurant_name: str | None
    confirmation_id: UUID
    status: str
    subtotal_inr: Decimal
    delivery_fee_inr: Decimal
    total_inr: Decimal
    eta_minutes: int | None
    high_value_acknowledged: bool
    delivery_address_snapshot: dict
    placed_at: datetime
    items: list[OrderItemSnapshot]
    status_history: list[StatusHistoryEntry]
