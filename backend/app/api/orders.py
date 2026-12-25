"""Order preview, confirmation-bound placement, tracking, cancellation, and simulator routes."""

from __future__ import annotations

import time
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_user_context
from app.core.config import settings
from app.db.session import SessionLocal, get_db
from app.schemas.orders import (
    OrderPreviewResponse,
    OrderResponse,
    PlaceOrderRequest,
)
from app.services import order_service
from app.services.user_context import UserContext

router = APIRouter(prefix="/api/orders", tags=["orders"])


def _run_status_simulator(order_id: uuid.UUID) -> None:
    """Background task advancing one order through valid status transitions."""
    if not settings.ORDER_SIMULATION_ENABLED:
        return
    db = SessionLocal()
    try:
        from app.models.order import Order
        from app.models.user import User
        from app.services.user_context import build_user_context

        order = db.get(Order, order_id)
        if order is None:
            return
        user = db.get(User, order.user_id)
        if user is None:
            return
        ctx = build_user_context(db, user)
        for _ in range(len(order_service.ORDER_PROGRESSION) - 1):
            time.sleep(settings.SIMULATOR_STEP_SECONDS)
            try:
                order_service.advance_order_status(db, ctx, order_id)
            except Exception:
                break
    finally:
        db.close()


@router.post("/preview", response_model=OrderPreviewResponse)
def preview_order(
    db: Session = Depends(get_db),
    ctx: UserContext = Depends(get_user_context),
):
    return order_service.preview_order(db, ctx)


@router.post("/place", response_model=OrderResponse)
def place_order(
    payload: PlaceOrderRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    ctx: UserContext = Depends(get_user_context),
):
    order = order_service.place_order(
        db,
        ctx,
        confirmation_id=payload.confirmation_id,
        high_value_acknowledged=payload.high_value_acknowledged,
    )
    if settings.ORDER_SIMULATION_ENABLED:
        background_tasks.add_task(_run_status_simulator, uuid.UUID(str(order["id"])))
    return order


@router.get("", response_model=list[OrderResponse])
def list_orders(ctx: UserContext = Depends(get_user_context), db: Session = Depends(get_db)):
    return order_service.list_orders(db, ctx)


@router.get("/{order_id}", response_model=OrderResponse)
def track_order(
    order_id: uuid.UUID,
    db: Session = Depends(get_db),
    ctx: UserContext = Depends(get_user_context),
):
    return order_service.serialize_order(db, ctx, order_id)


@router.post("/{order_id}/cancel", response_model=OrderResponse)
def cancel_order(
    order_id: uuid.UUID,
    db: Session = Depends(get_db),
    ctx: UserContext = Depends(get_user_context),
):
    return order_service.cancel_order(db, ctx, order_id)


@router.post("/{order_id}/advance", response_model=OrderResponse)
def advance_order(
    order_id: uuid.UUID,
    db: Session = Depends(get_db),
    ctx: UserContext = Depends(get_user_context),
):
    """Deterministic simulator step: PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED."""
    return order_service.advance_order_status(db, ctx, order_id)
