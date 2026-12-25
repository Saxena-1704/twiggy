"""Restaurant and menu response schemas."""

from __future__ import annotations

from decimal import Decimal

from app.schemas.common import APIModel


class EtaInfo(APIModel):
    prep_minutes: int | None
    travel_minutes: int | None
    distance_km: float | None
    eta_minutes: int | None
    travel_unknown: bool


class RestaurantInfo(APIModel):
    id: str
    name: str
    city: str
    cuisine: str
    description: str | None
    lat: float
    lng: float
    rating: Decimal
    price_band: int
    is_open: bool
    source_open_hours: str
    is_currently_open: bool
    safe_dish_count: int | None
    eta: EtaInfo


class DishInfo(APIModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    allergens_complete: bool
    price_inr: Decimal
    prep_minutes: int
    rating: Decimal
    eta: EtaInfo
    allowed_for_user: bool
    violations: list[str]


class MenuResponse(APIModel):
    restaurant: RestaurantInfo
    dishes: list[DishInfo]
    safe_dish_count: int
