"""Restaurant opening-hours parsing and authoritative availability checks."""

from __future__ import annotations

from datetime import datetime, time

from app.core.errors import DomainError
from app.models.catalog import Restaurant, RestaurantHour


def parse_open_hours(source: str) -> tuple[time, time, bool]:
    """Parse 'HH:MM-HH:MM' into (open_time, close_time, is_overnight)."""
    if not source or "-" not in source:
        raise DomainError(
            status_code=500,
            code="invalid_open_hours",
            message="Restaurant has malformed source_open_hours",
            details={"source_open_hours": source},
        )
    open_str, close_str = source.split("-", 1)
    try:
        open_time = time.fromisoformat(open_str.strip())
        close_time = time.fromisoformat(close_str.strip())
    except ValueError as exc:
        raise DomainError(
            status_code=500,
            code="invalid_open_hours",
            message="Restaurant has malformed source_open_hours",
            details={"source_open_hours": source},
        ) from exc
    is_overnight = close_time <= open_time
    return open_time, close_time, is_overnight


def is_within_hours(hours: list[RestaurantHour], now: datetime) -> bool:
    """Check today's daily hours row, handling overnight (18:00-02:00) wrap-around."""
    if not hours:
        return False
    day_row = next((h for h in hours if h.day_of_week == now.weekday()), None)
    if day_row is None:
        return False
    t = now.timetz().replace(tzinfo=None)
    if day_row.is_overnight:
        return t >= day_row.open_time or t < day_row.close_time
    return day_row.open_time <= t < day_row.close_time


def is_restaurant_orderable(
    restaurant: Restaurant, now: datetime, hours: list[RestaurantHour] | None = None
) -> bool:
    """Authoritative availability: is_open AND local time within parsed hours."""
    if not restaurant.is_open:
        return False
    rows = hours if hours is not None else list(restaurant.hours)
    return is_within_hours(rows, now)


def assert_restaurant_orderable(
    restaurant: Restaurant, now: datetime, hours: list[RestaurantHour] | None = None
) -> None:
    if not restaurant.is_open:
        raise DomainError(
            status_code=409,
            code="restaurant_closed",
            message=f"Restaurant {restaurant.id} is currently closed",
            details={"restaurant_id": restaurant.id},
        )
    if not is_restaurant_orderable(restaurant, now, hours):
        raise DomainError(
            status_code=409,
            code="restaurant_outside_hours",
            message=f"Restaurant {restaurant.id} is outside its opening hours",
            details={
                "restaurant_id": restaurant.id,
                "source_open_hours": restaurant.source_open_hours,
            },
        )
