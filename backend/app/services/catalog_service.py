"""Catalog search, menu retrieval, ETA, and per-user safety annotations."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import normalize_city, now_local
from app.core.errors import DomainError
from app.models.catalog import Dish, DishAllergen, Restaurant
from app.services.availability import is_restaurant_orderable
from app.services.eta import estimate_eta
from app.services.safety import check_dish_safety
from app.services.user_context import UserContext


def dish_allergen_map(db: Session, dish_ids: list[str]) -> dict[str, list[str]]:
    if not dish_ids:
        return {}
    rows = db.execute(
        select(DishAllergen.dish_id, DishAllergen.allergen_code).where(
            DishAllergen.dish_id.in_(dish_ids)
        )
    ).all()
    result: dict[str, list[str]] = {dish_id: [] for dish_id in dish_ids}
    for dish_id, code in rows:
        result.setdefault(dish_id, []).append(code)
    return result


def dish_safety(ctx: UserContext, dish: Dish, allergens: list[str]) -> dict:
    result = check_dish_safety(
        user_diet=ctx.diet,
        user_allergens=ctx.allergens,
        veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        dish_allergens=allergens,
        allergens_complete=dish.allergens_complete,
    )
    return {"allowed": result.allowed, "violations": list(result.violations)}


def dish_eta(
    ctx: UserContext, dish: Dish, restaurant: Restaurant
) -> dict:
    est = estimate_eta(
        prep_minutes=dish.prep_minutes,
        restaurant_lat=restaurant.lat,
        restaurant_lng=restaurant.lng,
        user_coords=ctx.coords,
    )
    return {
        "prep_minutes": est.prep_minutes,
        "travel_minutes": est.travel_minutes,
        "distance_km": est.distance_km,
        "eta_minutes": est.eta_minutes,
        "travel_unknown": est.travel_unknown,
    }


def serialize_dish(
    dish: Dish, restaurant: Restaurant, ctx: UserContext, allergens: list[str]
) -> dict:
    safety = dish_safety(ctx, dish, allergens)
    eta = dish_eta(ctx, dish, restaurant)
    return {
        "id": dish.id,
        "restaurant_id": dish.restaurant_id,
        "name": dish.name,
        "veg_type": str(dish.veg_type),
        "jain_friendly": bool(dish.jain_friendly),
        "spice_level": dish.spice_level,
        "allergens": sorted(allergens),
        "allergens_complete": bool(dish.allergens_complete),
        "price_inr": Decimal(str(dish.price)).quantize(Decimal("0.01")),
        "prep_minutes": dish.prep_minutes,
        "rating": Decimal(str(dish.rating)),
        "eta": eta,
        "allowed_for_user": safety["allowed"],
        "violations": safety["violations"],
    }


def serialize_restaurant(
    restaurant: Restaurant,
    *,
    now: datetime,
    ctx: UserContext,
    safe_dish_count: int,
    representative_prep_minutes: int | None,
) -> dict:
    if representative_prep_minutes is None:
        eta_out = {
            "prep_minutes": None,
            "travel_minutes": None,
            "distance_km": None,
            "eta_minutes": None,
            "travel_unknown": True,
        }
    else:
        est = estimate_eta(
            prep_minutes=representative_prep_minutes,
            restaurant_lat=restaurant.lat,
            restaurant_lng=restaurant.lng,
            user_coords=ctx.coords,
        )
        eta_out = {
            "prep_minutes": est.prep_minutes,
            "travel_minutes": est.travel_minutes,
            "distance_km": est.distance_km,
            "eta_minutes": est.eta_minutes,
            "travel_unknown": est.travel_unknown,
        }
    return {
        "id": restaurant.id,
        "name": restaurant.name,
        "city": restaurant.city,
        "cuisine": restaurant.cuisine,
        "description": restaurant.description,
        "lat": restaurant.lat,
        "lng": restaurant.lng,
        "rating": Decimal(str(restaurant.rating)),
        "price_band": restaurant.price_band,
        "is_open": bool(restaurant.is_open),
        "source_open_hours": restaurant.source_open_hours,
        "is_currently_open": is_restaurant_orderable(restaurant, now),
        "safe_dish_count": safe_dish_count,
        "eta": eta_out,
    }


def get_restaurant(db: Session, restaurant_id: str) -> Restaurant:
    restaurant = db.scalar(
        select(Restaurant)
        .options(selectinload(Restaurant.hours))
        .where(Restaurant.id == restaurant_id)
    )
    if restaurant is None:
        raise DomainError(
            status_code=404,
            code="restaurant_not_found",
            message=f"Restaurant {restaurant_id} not found",
            details={"restaurant_id": restaurant_id},
        )
    return restaurant


def get_menu(
    db: Session, restaurant_id: str, ctx: UserContext, now: datetime | None = None
) -> dict:
    restaurant = get_restaurant(db, restaurant_id)
    now = now or now_local()
    dishes = db.scalars(
        select(Dish)
        .where(Dish.restaurant_id == restaurant_id)
        .order_by(Dish.id)
    ).all()
    a_map = dish_allergen_map(db, [d.id for d in dishes])
    serialized = [serialize_dish(d, restaurant, ctx, a_map.get(d.id, [])) for d in dishes]
    safe = [d for d in serialized if d["allowed_for_user"]]
    min_prep = min((d["prep_minutes"] for d in safe), default=None)
    return {
        "restaurant": serialize_restaurant(
            restaurant,
            now=now,
            ctx=ctx,
            safe_dish_count=len(safe),
            representative_prep_minutes=min_prep,
        ),
        "dishes": serialized,
        "safe_dish_count": len(safe),
    }


def search_restaurants(
    db: Session,
    ctx: UserContext,
    *,
    city: str | None = None,
    cuisine: str | None = None,
    veg_only: bool | None = None,
    min_rating: float | None = None,
    max_price: Decimal | None = None,
    max_eta: int | None = None,
    open_only: bool = False,
    now: datetime | None = None,
) -> list[dict]:
    """Search restaurants using city, cuisine, diet suitability, price, rating, ETA."""
    now = now or now_local()
    stmt = select(Restaurant).options(selectinload(Restaurant.hours)).order_by(Restaurant.id)
    if city:
        stmt = stmt.where(Restaurant.city == (normalize_city(city) or city))
    if cuisine:
        stmt = stmt.where(Restaurant.cuisine == cuisine)
    restaurants = db.scalars(stmt).all()
    if not restaurants:
        return []

    r_ids = [r.id for r in restaurants]
    dishes = db.scalars(select(Dish).where(Dish.restaurant_id.in_(r_ids))).all()
    a_map = dish_allergen_map(db, [d.id for d in dishes])
    by_restaurant: dict[str, list[Dish]] = {}
    for d in dishes:
        by_restaurant.setdefault(d.restaurant_id, []).append(d)

    results: list[dict] = []
    for restaurant in restaurants:
        r_dishes = by_restaurant.get(restaurant.id, [])
        safe = [
            d for d in r_dishes
            if check_dish_safety(
                user_diet=ctx.diet,
                user_allergens=ctx.allergens,
                veg_type=d.veg_type,
                jain_friendly=d.jain_friendly,
                dish_allergens=a_map.get(d.id, []),
                allergens_complete=d.allergens_complete,
            ).allowed
        ]
        eligible = [d for d in safe if d.veg_type == "veg"] if veg_only else safe
        if not eligible:
            continue
        priced = [d for d in eligible if max_price is None or Decimal(str(d.price)) <= max_price]
        if max_price is not None and not priced:
            continue
        min_prep = min((d.prep_minutes for d in priced), default=None)
        if min_prep is None:
            continue
        est = estimate_eta(
            prep_minutes=min_prep,
            restaurant_lat=restaurant.lat,
            restaurant_lng=restaurant.lng,
            user_coords=ctx.coords,
        )
        if max_eta is not None:
            if est.eta_minutes is None or est.eta_minutes > max_eta:
                continue
        if min_rating is not None and float(restaurant.rating) < min_rating:
            continue
        if open_only and not is_restaurant_orderable(restaurant, now):
            continue
        results.append(
            serialize_restaurant(
                restaurant,
                now=now,
                ctx=ctx,
                safe_dish_count=len(safe),
                representative_prep_minutes=min_prep,
            )
        )
    return results
