"""Cart request/response schemas."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import Field

from app.schemas.common import APIModel


class CartAddItemRequest(APIModel):
    dish_id: str = Field(min_length=5, max_length=8)
    quantity: int = Field(default=1, ge=1, le=99)


class CartItemInfo(APIModel):
    dish_id: str
    name: str
    quantity: int
    unit_price_inr: Decimal
    line_total_inr: Decimal
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    allergens_complete: bool
    spice_level: int
    prep_minutes: int
    allowed_for_user: bool
    violations: list[str]


class CartResponse(APIModel):
    cart_id: UUID | None
    restaurant_id: str | None
    items: list[CartItemInfo]
    subtotal_inr: Decimal
    delivery_fee_inr: Decimal
    total_inr: Decimal
    requires_high_value_ack: bool
    threshold_inr: Decimal
    snapshot_hash: str | None
    updated_at: datetime | None
