"""Deterministic delivery ETA calculation (prep time + haversine travel time)."""

from __future__ import annotations

import math
from dataclasses import dataclass

from app.core.config import CITY_CENTROIDS, settings

EARTH_RADIUS_KM = 6371.0088


@dataclass(frozen=True)
class Coordinates:
    lat: float
    lng: float


@dataclass(frozen=True)
class EtaEstimate:
    prep_minutes: int
    distance_km: float | None
    travel_minutes: int | None
    eta_minutes: int | None
    travel_unknown: bool


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance between two WGS84 coordinates in kilometres."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def travel_minutes(distance_km: float, avg_speed_kmph: float | None = None) -> int:
    speed = avg_speed_kmph if avg_speed_kmph is not None else settings.AVG_SPEED_KMPH
    if speed <= 0:
        raise ValueError("avg_speed_kmph must be positive")
    return math.ceil((distance_km / speed) * 60.0)


def resolve_user_coordinates(
    *, lat: float | None, lng: float | None, city: str | None
) -> Coordinates | None:
    """Use explicit address coordinates, else the documented city centroid, else None."""
    if lat is not None and lng is not None:
        return Coordinates(lat=lat, lng=lng)
    if city and city in CITY_CENTROIDS:
        c_lat, c_lng = CITY_CENTROIDS[city]
        return Coordinates(lat=c_lat, lng=c_lng)
    return None


def estimate_eta(
    *,
    prep_minutes: int,
    restaurant_lat: float | None,
    restaurant_lng: float | None,
    user_coords: Coordinates | None,
    avg_speed_kmph: float | None = None,
) -> EtaEstimate:
    """ETA = prep_minutes + ceil(haversine_km / AVG_SPEED_KMPH * 60).

    If either coordinate is unavailable, travel time is explicitly unknown (None)
    rather than invented; prep_minutes is still returned for transparency.
    """
    if (
        restaurant_lat is None
        or restaurant_lng is None
        or user_coords is None
    ):
        return EtaEstimate(
            prep_minutes=prep_minutes,
            distance_km=None,
            travel_minutes=None,
            eta_minutes=None,
            travel_unknown=True,
        )
    distance = haversine_km(
        restaurant_lat, restaurant_lng, user_coords.lat, user_coords.lng
    )
    travel = travel_minutes(distance, avg_speed_kmph)
    return EtaEstimate(
        prep_minutes=prep_minutes,
        distance_km=round(distance, 3),
        travel_minutes=travel,
        eta_minutes=prep_minutes + travel,
        travel_unknown=False,
    )
