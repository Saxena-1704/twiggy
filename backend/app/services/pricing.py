"""Fixed-precision INR money helpers and cart snapshot hashing."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable

from app.core.config import settings

INR_QUANT = Decimal("0.01")


def inr(value: Decimal | int | str | float) -> Decimal:
    return Decimal(str(value)).quantize(INR_QUANT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Totals:
    subtotal_inr: Decimal
    delivery_fee_inr: Decimal
    total_inr: Decimal


def calculate_totals(
    items: Iterable[tuple[Decimal, int]],
    delivery_fee: Decimal | None = None,
) -> Totals:
    fee = inr(settings.DELIVERY_FEE_INR if delivery_fee is None else delivery_fee)
    subtotal = inr(sum((inr(price) * int(qty) for price, qty in items), Decimal("0.00")))
    return Totals(
        subtotal_inr=subtotal,
        delivery_fee_inr=fee,
        total_inr=inr(subtotal + fee),
    )


def requires_high_value_ack(total_inr: Decimal) -> bool:
    return inr(total_inr) > settings.HIGH_VALUE_THRESHOLD_INR


def build_cart_snapshot_hash(
    *,
    user_id: uuid.UUID,
    cart_id: uuid.UUID,
    restaurant_id: str,
    diet: str,
    user_allergens: Iterable[str],
    items: Iterable[dict],
) -> str:
    """SHA-256 of canonical cart + user safety context.

    Binding user safety context makes a profile change invalidate outstanding
    confirmations even if cart items are unchanged.
    """
    canonical = {
        "user_id": str(user_id),
        "cart_id": str(cart_id),
        "restaurant_id": restaurant_id,
        "diet": diet,
        "allergens": sorted(set(user_allergens)),
        "items": sorted(
            [
                {
                    "dish_id": str(item["dish_id"]),
                    "quantity": int(item["quantity"]),
                    "unit_price_inr": str(inr(item["unit_price_inr"])),
                }
                for item in items
            ],
            key=lambda x: x["dish_id"],
        ),
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
