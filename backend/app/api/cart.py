"""Authenticated cart routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import get_user_context
from app.db.session import get_db
from app.schemas.cart import CartAddItemRequest, CartResponse
from app.services import cart_service
from app.services.user_context import UserContext

router = APIRouter(prefix="/api/cart", tags=["cart"])


@router.get("", response_model=CartResponse)
def view_cart(
    db: Session = Depends(get_db),
    ctx: UserContext = Depends(get_user_context),
):
    return cart_service.serialize_cart(db, cart_service.get_active_cart(db, ctx), ctx)


@router.post("/items", response_model=CartResponse)
def add_or_update_cart_item(
    payload: CartAddItemRequest,
    db: Session = Depends(get_db),
    ctx: UserContext = Depends(get_user_context),
):
    return cart_service.set_cart_item(
        db, ctx, dish_id=payload.dish_id, quantity=payload.quantity
    )


@router.patch("/items/{dish_id}", response_model=CartResponse)
def update_cart_item_quantity(
    dish_id: str,
    quantity: int = Query(ge=1, le=99),
    db: Session = Depends(get_db),
    ctx: UserContext = Depends(get_user_context),
):
    return cart_service.set_cart_item(db, ctx, dish_id=dish_id, quantity=quantity)


@router.delete("/items/{dish_id}", response_model=CartResponse)
def delete_cart_item(
    dish_id: str,
    db: Session = Depends(get_db),
    ctx: UserContext = Depends(get_user_context),
):
    return cart_service.remove_cart_item(db, ctx, dish_id=dish_id)


@router.delete("", response_model=CartResponse)
def clear_cart(
    response: Response,
    db: Session = Depends(get_db),
    ctx: UserContext = Depends(get_user_context),
):
    response.headers["Cache-Control"] = "no-store"
    return cart_service.clear_cart(db, ctx)
