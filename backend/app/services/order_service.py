"""Authoritative preview, confirmation-bound placement, tracking, cancellation, and simulator."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import now_local, settings
from app.core.errors import DomainError
from app.models.cart import Cart, CartItem
from app.models.catalog import Restaurant
from app.models.enums import CANCELLABLE_STATUSES, CartStatus, OrderStatus, VALID_STATUS_TRANSITIONS
from app.models.order import Order, OrderConfirmation, OrderItem, OrderStatusHistory
from app.services.availability import assert_restaurant_orderable
from app.services.confirmation_service import assert_confirmation_usable
from app.services.cart_service import (
    compute_snapshot_hash,
    get_active_cart,
    invalidate_confirmations,
    load_cart_lines,
)
from app.services.eta import estimate_eta
from app.services.pricing import inr, requires_high_value_ack
from app.services.user_context import UserContext

ORDER_PROGRESSION = [
    OrderStatus.PLACED,
    OrderStatus.ACCEPTED,
    OrderStatus.PREPARING,
    OrderStatus.OUT_FOR_DELIVERY,
    OrderStatus.DELIVERED,
]


def validate_cart_for_order(
    db: Session, cart: Cart | None, ctx: UserContext, now: datetime
) -> dict:
    """Revalidate availability, diet/allergen safety, and prices at authoritative boundaries."""
    if cart is None or not cart.items:
        raise DomainError(
            status_code=409, code="empty_cart", message="Cart is empty"
        )
    restaurant = db.scalar(
        select(Restaurant)
        .options(selectinload(Restaurant.hours))
        .where(Restaurant.id == cart.restaurant_id)
    )
    if restaurant is None:
        raise DomainError(status_code=409, code="restaurant_not_found", message="Cart restaurant not found")
    assert_restaurant_orderable(restaurant, now)

    lines = load_cart_lines(db, cart, ctx)
    violations = [
        {"dish_id": line["dish_id"], "violations": line["violations"]}
        for line in lines
        if not line["allowed_for_user"]
    ]
    if violations:
        raise DomainError(
            status_code=422,
            code="safety_violation",
            message="One or more cart items violate diet or allergen restrictions",
            details={"violations": violations},
        )

    subtotal = inr(sum((line["line_total_inr"] for line in lines), Decimal("0.00")))
    delivery_fee = inr(settings.DELIVERY_FEE_INR)
    total = inr(subtotal + delivery_fee)
    snapshot_hash = compute_snapshot_hash(cart, lines, ctx)
    max_prep = max(line["prep_minutes"] for line in lines)
    eta = estimate_eta(
        prep_minutes=max_prep,
        restaurant_lat=restaurant.lat,
        restaurant_lng=restaurant.lng,
        user_coords=ctx.coords,
    )
    return {
        "restaurant": restaurant,
        "lines": lines,
        "subtotal_inr": subtotal,
        "delivery_fee_inr": delivery_fee,
        "total_inr": total,
        "snapshot_hash": snapshot_hash,
        "eta_minutes": eta.eta_minutes,
        "travel_unknown": eta.travel_unknown,
    }


def _get_active_cart_locked(db: Session, ctx: UserContext) -> Cart | None:
    return db.scalar(
        select(Cart)
        .options(selectinload(Cart.items).selectinload(CartItem.dish))
        .where(Cart.user_id == ctx.user.id, Cart.status == CartStatus.ACTIVE)
        .with_for_update()
    )


def preview_order(db: Session, ctx: UserContext, now: datetime | None = None) -> dict:
    """Create a persisted, expiring, user-bound, cart-snapshot-bound confirmation."""
    now = now or now_local()
    cart = _get_active_cart_locked(db, ctx)
    validated = validate_cart_for_order(db, cart, ctx, now)
    assert cart is not None

    # Only the most recent preview for a cart remains valid.
    invalidate_confirmations(db, cart.id, now)
    expires_at = now + timedelta(minutes=settings.CONFIRMATION_TTL_MINUTES)
    high_value = requires_high_value_ack(validated["total_inr"])
    conf = OrderConfirmation(
        user_id=ctx.user.id,
        cart_id=cart.id,
        cart_snapshot_hash=validated["snapshot_hash"],
        subtotal_inr=validated["subtotal_inr"],
        delivery_fee_inr=validated["delivery_fee_inr"],
        total_inr=validated["total_inr"],
        requires_high_value_ack=high_value,
        expires_at=expires_at,
    )
    db.add(conf)
    db.flush()

    restaurant: Restaurant = validated["restaurant"]
    lines = validated["lines"]
    items_text = ", ".join(f"{l['quantity']}x {l['name']}" for l in lines)
    eta_text = (
        f"~{validated['eta_minutes']} min"
        if validated["eta_minutes"] is not None
        else "ETA unavailable (travel distance unknown)"
    )
    preview_text = (
        f"Order from {restaurant.name} ({restaurant.city}): {items_text}. "
        f"Subtotal Rs. {validated['subtotal_inr']:.2f}, "
        f"delivery Rs. {validated['delivery_fee_inr']:.2f}, "
        f"total Rs. {validated['total_inr']:.2f}. Estimated arrival: {eta_text}. "
        f"Confirmation ID: {conf.id}. Valid until {expires_at.isoformat()}."
    )
    if high_value:
        preview_text += (
            f" This order exceeds Rs. {settings.HIGH_VALUE_THRESHOLD_INR:.2f} and requires "
            "explicit high-value acknowledgement (high_value_acknowledged=true)."
        )
    db.commit()
    return {
        "confirmation_id": conf.id,
        "expires_at": expires_at,
        "cart_id": cart.id,
        "restaurant_id": restaurant.id,
        "restaurant_name": restaurant.name,
        "items": lines,
        "subtotal_inr": validated["subtotal_inr"],
        "delivery_fee_inr": validated["delivery_fee_inr"],
        "total_inr": validated["total_inr"],
        "requires_high_value_ack": high_value,
        "threshold_inr": settings.HIGH_VALUE_THRESHOLD_INR,
        "snapshot_hash": validated["snapshot_hash"],
        "eta_minutes": validated["eta_minutes"],
        "travel_unknown": validated["travel_unknown"],
        "preview": preview_text,
    }


def place_order(
    db: Session,
    ctx: UserContext,
    *,
    confirmation_id: uuid.UUID,
    high_value_acknowledged: bool = False,
    now: datetime | None = None,
) -> dict:
    """Consume a valid confirmation and place the order atomically."""
    now = now or now_local()
    try:
        # Consistent lock order with preview_order / cart mutations: cart first, then confirmation.
        cart = _get_active_cart_locked(db, ctx)
        conf = db.scalar(
            select(OrderConfirmation)
            .where(OrderConfirmation.id == confirmation_id)
            .with_for_update()
        )
        if conf is None:
            raise DomainError(
                status_code=404,
                code="confirmation_not_found",
                message="Confirmation ID not found",
            )
        assert_confirmation_usable(conf, user_id=ctx.user.id, now=now)
        if cart is None or cart.id != conf.cart_id:
            raise DomainError(
                status_code=409,
                code="stale_cart",
                message="Cart has changed or was already checked out since preview",
            )
        validated = validate_cart_for_order(db, cart, ctx, now)
        if validated["snapshot_hash"] != conf.cart_snapshot_hash:
            raise DomainError(
                status_code=409,
                code="stale_cart",
                message="Cart contents changed since preview",
            )
        if (
            validated["subtotal_inr"] != conf.subtotal_inr
            or validated["delivery_fee_inr"] != conf.delivery_fee_inr
            or validated["total_inr"] != conf.total_inr
        ):
            raise DomainError(
                status_code=409,
                code="price_changed",
                message="Prices changed since preview; request a new preview",
            )
        if conf.requires_high_value_ack and not high_value_acknowledged:
            raise DomainError(
                status_code=422,
                code="high_value_ack_required",
                message=(
                    f"Order total exceeds Rs. {settings.HIGH_VALUE_THRESHOLD_INR:.2f}; "
                    "explicit high_value_acknowledged=true is required"
                ),
                details={
                    "total_inr": conf.total_inr,
                    "threshold_inr": settings.HIGH_VALUE_THRESHOLD_INR,
                },
            )

        restaurant: Restaurant = validated["restaurant"]
        order = Order(
            user_id=ctx.user.id,
            restaurant_id=restaurant.id,
            confirmation_id=conf.id,
            status=OrderStatus.PLACED,
            subtotal_inr=validated["subtotal_inr"],
            delivery_fee_inr=validated["delivery_fee_inr"],
            total_inr=validated["total_inr"],
            eta_minutes=validated["eta_minutes"],
            high_value_acknowledged=bool(high_value_acknowledged),
            delivery_address_snapshot=ctx.address_snapshot,
            placed_at=now,
        )
        db.add(order)
        db.flush()

        for line in validated["lines"]:
            db.add(
                OrderItem(
                    order_id=order.id,
                    dish_id=line["dish_id"],
                    dish_name=line["name"],
                    veg_type=line["veg_type"],
                    jain_friendly=line["jain_friendly"],
                    allergens_snapshot=line["allergens"],
                    allergens_complete=line["allergens_complete"],
                    unit_price_inr=line["unit_price_inr"],
                    quantity=line["quantity"],
                    line_total_inr=line["line_total_inr"],
                )
            )
        db.add(
            OrderStatusHistory(
                order_id=order.id,
                from_status=None,
                to_status=OrderStatus.PLACED,
                changed_at=now,
                note="Order placed after server-side validation",
            )
        )
        conf.consumed_at = now
        cart.status = CartStatus.CHECKED_OUT
        db.commit()
    except DomainError:
        db.rollback()
        raise
    return serialize_order(db, ctx, order.id)


def _owned_order(db: Session, ctx: UserContext, order_id: uuid.UUID, *, lock: bool = False) -> Order:
    stmt = (
        select(Order)
        .options(
            selectinload(Order.items),
            selectinload(Order.status_history),
            selectinload(Order.restaurant),
        )
        .where(Order.id == order_id, Order.user_id == ctx.user.id)
    )
    if lock:
        stmt = stmt.with_for_update()
    order = db.scalar(stmt)
    if order is None:
        raise DomainError(
            status_code=404, code="order_not_found", message="Order not found for this user"
        )
    return order


def serialize_order(db: Session, ctx: UserContext, order_id: uuid.UUID) -> dict:
    order = _owned_order(db, ctx, order_id)
    return {
        "id": order.id,
        "user_id": order.user_id,
        "restaurant_id": order.restaurant_id,
        "restaurant_name": order.restaurant.name if order.restaurant else None,
        "confirmation_id": order.confirmation_id,
        "status": str(order.status),
        "subtotal_inr": order.subtotal_inr,
        "delivery_fee_inr": order.delivery_fee_inr,
        "total_inr": order.total_inr,
        "eta_minutes": order.eta_minutes,
        "high_value_acknowledged": order.high_value_acknowledged,
        "delivery_address_snapshot": order.delivery_address_snapshot,
        "placed_at": order.placed_at,
        "items": [
            {
                "dish_id": i.dish_id,
                "dish_name": i.dish_name,
                "veg_type": i.veg_type,
                "jain_friendly": i.jain_friendly,
                "allergens": i.allergens_snapshot,
                "allergens_complete": i.allergens_complete,
                "unit_price_inr": i.unit_price_inr,
                "quantity": i.quantity,
                "line_total_inr": i.line_total_inr,
            }
            for i in sorted(order.items, key=lambda x: x.dish_id)
        ],
        "status_history": [
            {
                "from_status": h.from_status,
                "to_status": h.to_status,
                "changed_at": h.changed_at,
                "note": h.note,
            }
            for h in sorted(order.status_history, key=lambda x: x.changed_at)
        ],
    }


def list_orders(db: Session, ctx: UserContext) -> list[dict]:
    ids = db.scalars(
        select(Order.id).where(Order.user_id == ctx.user.id).order_by(Order.placed_at.desc())
    ).all()
    return [serialize_order(db, ctx, oid) for oid in ids]


def cancel_order(db: Session, ctx: UserContext, order_id: uuid.UUID) -> dict:
    try:
        order = _owned_order(db, ctx, order_id, lock=True)
        status = OrderStatus(str(order.status))
        if status not in CANCELLABLE_STATUSES:
            raise DomainError(
                status_code=409,
                code="order_not_cancellable",
                message=f"Order in status {status.value} cannot be cancelled",
                details={"status": status.value},
            )
        now = now_local()
        order.status = OrderStatus.CANCELLED
        db.add(
            OrderStatusHistory(
                order_id=order.id,
                from_status=status.value,
                to_status=OrderStatus.CANCELLED,
                changed_at=now,
                note="Cancelled by user",
            )
        )
        db.commit()
    except DomainError:
        db.rollback()
        raise
    return serialize_order(db, ctx, order_id)


def advance_order_status(db: Session, ctx: UserContext, order_id: uuid.UUID) -> dict:
    """Simulator: advance one valid step in the order lifecycle."""
    try:
        order = _owned_order(db, ctx, order_id, lock=True)
        status = OrderStatus(str(order.status))
        if status not in ORDER_PROGRESSION:
            raise DomainError(
                status_code=409,
                code="no_valid_transition",
                message=f"Order in status {status.value} cannot advance",
            )
        idx = ORDER_PROGRESSION.index(status)
        if idx + 1 >= len(ORDER_PROGRESSION):
            raise DomainError(
                status_code=409,
                code="no_valid_transition",
                message="Order is already delivered",
            )
        next_status = ORDER_PROGRESSION[idx + 1]
        if next_status not in VALID_STATUS_TRANSITIONS[status]:
            raise DomainError(status_code=409, code="invalid_transition", message="Invalid transition")
        now = now_local()
        order.status = next_status
        db.add(
            OrderStatusHistory(
                order_id=order.id,
                from_status=status.value,
                to_status=next_status.value,
                changed_at=now,
                note="Status simulator",
            )
        )
        db.commit()
    except DomainError:
        db.rollback()
        raise
    return serialize_order(db, ctx, order_id)
