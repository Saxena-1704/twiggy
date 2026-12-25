"""Resolved authenticated-user context for server-side safety and ETA."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import DomainError
from app.models.user import User, UserProfile
from app.services.eta import Coordinates, resolve_user_coordinates


@dataclass(frozen=True)
class UserContext:
    user: User
    profile: UserProfile
    allergens: frozenset[str]
    coords: Coordinates | None
    address_snapshot: dict

    @property
    def diet(self) -> str:
        return str(self.profile.diet)

    @property
    def city(self) -> str:
        return self.profile.city


def build_user_context(db: Session, user: User) -> UserContext:
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    if profile is None:
        raise DomainError(
            status_code=500, code="missing_profile", message="Authenticated user has no profile"
        )
    from app.models.user import UserAllergen

    allergen_codes = frozenset(
        db.scalars(
            select(UserAllergen.allergen_code).where(UserAllergen.user_id == user.id)
        ).all()
    )
    coords = resolve_user_coordinates(
        lat=profile.lat, lng=profile.lng, city=profile.city
    )
    address_snapshot = {
        "line1": profile.address_line,
        "city": profile.city,
        "lat": profile.lat,
        "lng": profile.lng,
    }
    return UserContext(
        user=user,
        profile=profile,
        allergens=allergen_codes,
        coords=coords,
        address_snapshot=address_snapshot,
    )
