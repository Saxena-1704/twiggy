"""Restaurant search and menu routes."""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_user_context
from app.db.session import get_db
from app.schemas.restaurant import MenuResponse, RestaurantInfo
from app.services.catalog_service import get_menu, search_restaurants
from app.services.user_context import UserContext

router = APIRouter(prefix="/api/restaurants", tags=["catalog"])


@router.get("", response_model=list[RestaurantInfo])
def list_restaurants(
    city: str | None = Query(default=None),
    cuisine: str | None = Query(default=None),
    veg_only: bool | None = Query(
        default=None,
        description="Only restaurants with at least one dish safe for the user's diet/allergens",
    ),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_price: Decimal | None = Query(
        default=None, ge=0, description="Maximum safe dish price in INR"
    ),
    max_eta: int | None = Query(
        default=None, ge=0, description="Maximum ETA in minutes (prep + travel)"
    ),
    open_only: bool = Query(default=False),
    db: Session = Depends(get_db),
    ctx: UserContext = Depends(get_user_context),
):
    return search_restaurants(
        db,
        ctx,
        city=city,
        cuisine=cuisine,
        veg_only=veg_only,
        min_rating=min_rating,
        max_price=max_price,
        max_eta=max_eta,
        open_only=open_only,
    )


@router.get("/{restaurant_id}/menu", response_model=MenuResponse)
def get_menu_route(
    restaurant_id: str,
    db: Session = Depends(get_db),
    ctx: UserContext = Depends(get_user_context),
):
    return get_menu(db, restaurant_id, ctx)
