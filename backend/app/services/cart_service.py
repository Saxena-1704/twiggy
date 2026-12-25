"""Authoritative cart management, safety validation, and confirmation invalidation."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import now_local, settings
from app.core.errors import DomainError
from app.models.cart import Cart, CartItem
from app.models.catalog import Dish, Restaurant
from app.models.enums import CartStatus
from app.models.order import OrderConfirmation
from app.services.availability import assert_restaurant_orderable
from app.services.catalog_service import dish_allergen_map, get_restaurant
from app.services.pricing import (
    build_cart_snapshot_hash,
    calculate_totals,
    inr,
    requires_high_value_ack,
)
from app.services.safety import check_dish_safety
from app.services.user_context import UserContext


def get_active_cart(db: Session, ctx: UserContext) -> Cart | None:
    return db.scalar(
        select(Cart)
        .options(selectinload(Cart.items).selectinload(CartItem.dish))
        .where(Cart.user_id == ctx.user.id, Cart.status == CartStatus.ACTIVE)
    )


def _get_active_cart_locked(db: Session, ctx: UserContext) -> Cart | None:
    return db.scalar(
        select(Cart)
        .options(selectinload(Cart.items).selectinload(CartItem.dish))
        .where(Cart.user_id == ctx.user.id, Cart.status == CartStatus.ACTIVE)
        .with_for_update()
    )


def get_or_create_active_cart(db: Session, ctx: UserContext, restaurant_id: str) -> Cart:
    cart = _get_active_cart_locked(db, ctx)
    if cart is None:
        cart = Cart(user_id=ctx.user.id, restaurant_id=restaurant_id, status=CartStatus.ACTIVE)
        db.add(cart)
        db.flush()
    elif cart.restaurant_id is None and not cart.items:
        cart.restaurant_id = restaurant_id
        db.flush()
    elif cart.restaurant_id != restaurant_id:
        raise DomainError(
            status_code=409,
            code="single_restaurant_cart",
            message="Cart already contains items from another restaurant; clear it first",
            details={
                "current_restaurant_id": cart.restaurant_id,
                "requested_restaurant_id": restaurant_id,
            },
        )
    return cart


def invalidate_confirmations(db: Session, cart_id: uuid.UUID, now: datetime) -> None:
    """Any cart mutation invalidates outstanding confirmations for that cart."""
    stale = db.scalars(
        select(OrderConfirmation)
        .where(
            OrderConfirmation.cart_id == cart_id,
            OrderConfirmation.consumed_at.is_(None),
            OrderConfirmation.invalidated_at.is_(None),
        )
        .with_for_update()
    ).all()
    for conf in stale:
        conf.invalidated_at = now
    if stale:
        db.flush()


def load_cart_lines(db: Session, cart: Cart, ctx: UserContext) -> list[dict]:
    if not cart.items:
        return []
    a_map = dish_allergen_map(db, [item.dish_id for item in cart.items])
    lines: list[dict] = []
    for item in sorted(cart.items, key=lambda i: i.dish_id):
        dish = item.dish
        if dish is None:
            raise DomainError(
                status_code=409, code="dish_unavailable", message="Cart references a missing dish"
            )
        allergens = a_map.get(dish.id, [])
        safety = check_dish_safety(
            user_diet=ctx.diet,
            user_allergens=ctx.allergens,
            veg_type=dish.veg_type,
            jain_friendly=dish.jain_friendly,
            dish_allergens=allergens,
            allergens_complete=dish.allergens_complete,
        )
        unit_price = inr(dish.price)
        lines.append(
            {
                "dish_id": dish.id,
                "name": dish.name,
                "quantity": item.quantity,
                "unit_price_inr": unit_price,
                "line_total_inr": inr(unit_price * item.quantity),
                "veg_type": str(dish.veg_type),
                "jain_friendly": bool(dish.jain_friendly),
                "allergens": sorted(allergens),
                "allergens_complete": bool(dish.allergens_complete),
                "spice_level": dish.spice_level,
                "prep_minutes": dish.prep_minutes,
                "allowed_for_user": safety.allowed,
                "violations": list(safety.violations),
            }
        )
    return lines


def compute_snapshot_hash(cart: Cart, lines: list[dict], ctx: UserContext) -> str:
    return build_cart_snapshot_hash(
        user_id=ctx.user.id,
        cart_id=cart.id,
        restaurant_id=cart.restaurant_id or "",
        diet=ctx.diet,
        user_allergens=ctx.allergens,
        items=lines,
    )


def serialize_cart(db: Session, cart: Cart | None, ctx: UserContext) -> dict:
    if cart is None:
        return {
            "cart_id": None,
            "restaurant_id": None,
            "items": [],
            "subtotal_inr": Decimal("0.00"),
            "delivery_fee_inr": Decimal("0.00"),
            "total_inr": Decimal("0.00"),
            "requires_high_value_ack": False,
            "threshold_inr": settings.HIGH_VALUE_THRESHOLD_INR,
            "snapshot_hash": None,
            "updated_at": None,
        }
    lines = load_cart_lines(db, cart, ctx)
    totals = calculate_totals([(l["unit_price_inr"], l["quantity"]) for l in lines])
    return {
        "cart_id": cart.id,
        "restaurant_id": cart.restaurant_id,
        "items": lines,
        "subtotal_inr": totals.subtotal_inr,
        "delivery_fee_inr": totals.delivery_fee_inr,
        "total_inr": totals.total_inr,
        "requires_high_value_ack": requires_high_value_ack(totals.total_inr),
        "threshold_inr": Decimal("2000.00"),
        "snapshot_hash": compute_snapshot_hash(cart, lines, ctx),
        "updated_at": cart.updated_at,
    }


def _get_dish(db: Session, dish_id: str) -> Dish:
    dish = db.get(Dish, dish_id)
    if dish is None:
        raise DomainError(
            status_code=404,
            code="dish_not_found",
            message=f"Dish {dish_id} not found",
            details={"dish_id": dish_id},
        )
    return dish


def _validate_dish(db: Session, ctx: UserContext, dish: Dish, now: datetime) -> Restaurant:
    restaurant = get_restaurant(db, dish.restaurant_id)
    assert_restaurant_orderable(restaurant, now)
    allergens = dish_allergen_map(db, [dish.id]).get(dish.id, [])
    safety = check_dish_safety(
        user_diet=ctx.diet,
        user_allergens=ctx.allergens,
        veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        dish_allergens=allergens,
        allergens_complete=dish.allergens_complete,
    )
    if not safety.allowed:
        raise DomainError(
            status_code=422,
            code="safety_violation",
            message="Dish violates the authenticated user's diet or allergen restrictions",
            details={"dish_id": dish.id, "violations": list(safety.violations)},
        )
    return restaurant


def set_cart_item(
    db: Session, ctx: UserContext, *, dish_id: str, quantity: int, now: datetime | None = None
) -> dict:
    """Add or set the quantity of a dish in the active cart after server-side validation."""
    if quantity < 1 or quantity > 99:
        raise DomainError(
            status_code=422, code="invalid_quantity", message="Quantity must be between 1 and 99"
        )
    now = now or now_local()
    dish = _get_dish(db, dish_id)
    _validate_dish(db, ctx, dish, now)
    cart = get_or_create_active_cart(db, ctx, dish.restaurant_id)
    item = db.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish_id)
    )
    if item is None:
        db.add(
            CartItem(
                cart_id=cart.id,
                dish_id=dish_id,
                quantity=quantity,
                unit_price_inr=inr(dish.price),
            )
        )
    else:
        item.quantity = quantity
        item.unit_price_inr = inr(dish.price)
    db.flush()
    invalidate_confirmations(db, cart.id, now)
    db.commit()
    db.refresh(cart)
    return serialize_cart(db, cart, ctx)


def remove_cart_item(db: Session, ctx: UserContext, *, dish_id: str) -> dict:
    now = now_local()
    cart = _get_active_cart_locked(db, ctx)
    if cart is None:
        return serialize_cart(db, None, ctx)
    result = db.execute(
        delete(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish_id)
    )
    if result.rowcount:
        invalidate_confirmations(db, cart.id, now)
        if not db.scalars(select(CartItem.id).where(CartItem.cart_id == cart.id)).first():
            cart.restaurant_id = None
        db.flush()
        db.commit()
        db.refresh(cart)
    return serialize_cart(db, cart, ctx)


def clear_cart(db: Session, ctx: UserContext) -> dict:
    now = now_local()
    cart = _get_active_cart_locked(db, ctx)
    if cart is None:
        return serialize_cart(db, None, ctx)
    invalidate_confirmations(db, cart.id, now)
    db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    cart.restaurant_id = None
    db.flush()
    db.commit()
    db.refresh(cart)
    return serialize_cart(db, cart, ctx)
