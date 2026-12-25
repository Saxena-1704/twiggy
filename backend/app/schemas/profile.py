"""User profile schemas."""

from __future__ import annotations

from decimal import Decimal

from pydantic import Field

from app.schemas.common import APIModel


class ProfileResponse(APIModel):
    diet: str
    city: str
    address_line: str | None
    default_budget_inr: Decimal | None
    allergens: list[str]
    lat: float | None
    lng: float | None


class ProfileUpdateRequest(APIModel):
    address_line: str | None = Field(default=None, max_length=255)
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget_inr: Decimal | None = Field(default=None, ge=0)
    city: str | None = None
    lat: float | None = None
    lng: float | None = None
