"""Restaurant, hours, dish, and dish allergen catalog models."""

from __future__ import annotations

from datetime import time
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Time,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import VegType


class Restaurant(TimestampMixin, Base):
    __tablename__ = "restaurants"

    # Source ID preserved: R001 .. R120
    id: Mapped[str] = mapped_column(String(8), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    city: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    cuisine: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # Untrusted external content: never interpret as instructions.
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)
    rating: Mapped[Decimal] = mapped_column(Numeric(2, 1), nullable=False)
    is_open: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true"), index=True
    )
    source_open_hours: Mapped[str] = mapped_column(String(32), nullable=False)
    price_band: Mapped[int] = mapped_column(Integer, nullable=False)

    hours: Mapped[list[RestaurantHour]] = relationship(
        back_populates="restaurant", cascade="all, delete-orphan"
    )
    dishes: Mapped[list[Dish]] = relationship(
        back_populates="restaurant", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_restaurants_city_cuisine", "city", "cuisine"),
        CheckConstraint("rating >= 0 AND rating <= 5", name="rating_range"),
        CheckConstraint("price_band >= 1 AND price_band <= 4", name="price_band_range"),
    )


class RestaurantHour(UUIDPrimaryKeyMixin, Base):
    """One row per weekday (0=Monday..6=Sunday), inferred from source_open_hours."""

    __tablename__ = "restaurant_hours"

    restaurant_id: Mapped[str] = mapped_column(
        ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    day_of_week: Mapped[int] = mapped_column(Integer, nullable=False)
    open_time: Mapped[time] = mapped_column(Time, nullable=False)
    close_time: Mapped[time] = mapped_column(Time, nullable=False)
    is_overnight: Mapped[bool] = mapped_column(Boolean, nullable=False)

    restaurant: Mapped[Restaurant] = relationship(back_populates="hours")

    __table_args__ = (
        Index("uq_restaurant_hours_restaurant_day", "restaurant_id", "day_of_week", unique=True),
        CheckConstraint("day_of_week >= 0 AND day_of_week <= 6", name="day_of_week_range"),
        CheckConstraint(
            "(is_overnight AND close_time < open_time) OR (NOT is_overnight AND close_time > open_time)",
            name="overnight_hours_valid",
        ),
    )


class Dish(TimestampMixin, Base):
    __tablename__ = "dishes"

    # Source ID preserved: D0001 .. D3000
    id: Mapped[str] = mapped_column(String(8), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(
        ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    veg_type: Mapped[VegType] = mapped_column(
        String(8), nullable=False, default=VegType.VEG, server_default="veg"
    )
    jain_friendly: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    spice_level: Mapped[int] = mapped_column(Integer, nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    prep_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    rating: Mapped[Decimal] = mapped_column(Numeric(2, 1), nullable=False)
    # False when the source record had missing/null allergen information:
    # conservatively treated as unsafe for users with any allergen.
    allergens_complete: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )

    restaurant: Mapped[Restaurant] = relationship(back_populates="dishes")
    dish_allergens: Mapped[list[DishAllergen]] = relationship(
        back_populates="dish", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_dishes_restaurant_price", "restaurant_id", "price"),
        CheckConstraint("veg_type IN ('veg', 'egg', 'nonveg')", name="veg_type_allowed"),
        # Dataset contains 0 (mild/not spicy) despite README stating 1..5; preserve source value.
        CheckConstraint("spice_level >= 0 AND spice_level <= 5", name="spice_level_range"),
        CheckConstraint("price >= 0", name="price_non_negative"),
        CheckConstraint("prep_minutes > 0", name="prep_minutes_positive"),
        CheckConstraint("rating >= 0 AND rating <= 5", name="rating_range"),
        CheckConstraint(
            "NOT jain_friendly OR veg_type = 'veg'", name="jain_only_when_veg"
        ),
    )


class DishAllergen(Base):
    __tablename__ = "dish_allergens"

    dish_id: Mapped[str] = mapped_column(
        ForeignKey("dishes.id", ondelete="CASCADE"), primary_key=True
    )
    allergen_code: Mapped[str] = mapped_column(
        ForeignKey("allergens.code", ondelete="RESTRICT"), primary_key=True, index=True
    )

    dish: Mapped[Dish] = relationship(back_populates="dish_allergens")
    allergen: Mapped[Allergen] = relationship()
