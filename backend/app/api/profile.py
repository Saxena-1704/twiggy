"""User profile routes."""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from fastapi import APIRouter, Depends

from app.api.deps import get_user_context
from app.core.config import CITY_CENTROIDS
from app.core.errors import DomainError
from app.db.session import get_db
from app.models.user import UserAllergen
from app.schemas.profile import ProfileResponse, ProfileUpdateRequest
from app.services.auth_service import normalize_allergens, validate_profile_input
from app.services.cart_service import get_active_cart, invalidate_confirmations
from app.services.user_context import UserContext

router = APIRouter(prefix="/api", tags=["profile"])


@router.get("/profile", response_model=ProfileResponse)
def get_profile(ctx: UserContext = Depends(get_user_context)):
    return ProfileResponse(
        diet=str(ctx.profile.diet),
        city=ctx.profile.city,
        address_line=ctx.profile.address_line,
        default_budget_inr=ctx.profile.default_budget_inr,
        allergens=sorted(ctx.allergens),
        lat=ctx.profile.lat,
        lng=ctx.profile.lng,
    )


@router.put("/profile", response_model=ProfileResponse)
def update_profile(
    payload: ProfileUpdateRequest,
    db: Session = Depends(get_db),
    ctx: UserContext = Depends(get_user_context),
):
    diet = payload.diet or str(ctx.profile.diet)
    city = payload.city or ctx.profile.city
    allergens = (
        normalize_allergens(payload.allergens)
        if payload.allergens is not None
        else sorted(ctx.allergens)
    )
    budget = (
        payload.default_budget_inr
        if payload.default_budget_inr is not None
        else ctx.profile.default_budget_inr
    )
    if (payload.lat is None) != (payload.lng is None):
        raise DomainError(status_code=422, code="invalid_coordinates", message="Both lat and lng are required")
    if payload.lat is not None and not (-90 <= payload.lat <= 90):
        raise DomainError(status_code=422, code="invalid_coordinates", message="lat must be between -90 and 90")
    if payload.lng is not None and not (-180 <= payload.lng <= 180):
        raise DomainError(status_code=422, code="invalid_coordinates", message="lng must be between -180 and 180")
    diet_enum, allergens, canonical_city, budget = validate_profile_input(
        diet=diet, city=city, allergens=allergens, budget=budget
    )
    ctx.profile.diet = diet_enum
    ctx.profile.city = canonical_city
    ctx.profile.default_budget_inr = budget
    if payload.address_line is not None:
        ctx.profile.address_line = payload.address_line
    if payload.lat is not None and payload.lng is not None:
        ctx.profile.lat = payload.lat
        ctx.profile.lng = payload.lng
    elif payload.city is not None or (payload.address_line is not None and ctx.profile.lat is None):
        # Do not invent precise coordinates; use documented city centroid when city changes.
        if canonical_city in CITY_CENTROIDS:
            ctx.profile.lat, ctx.profile.lng = CITY_CENTROIDS[canonical_city]

    db.execute(delete(UserAllergen).where(UserAllergen.user_id == ctx.user.id))
    for code in allergens:
        db.add(UserAllergen(user_id=ctx.user.id, allergen_code=code))

    cart = get_active_cart(db, ctx)
    if cart is not None:
        from app.core.config import now_local

        invalidate_confirmations(db, cart.id, now_local())
    db.commit()
    db.refresh(ctx.profile)
    return ProfileResponse(
        diet=str(ctx.profile.diet),
        city=ctx.profile.city,
        address_line=ctx.profile.address_line,
        default_budget_inr=ctx.profile.default_budget_inr,
        allergens=allergens,
        lat=ctx.profile.lat,
        lng=ctx.profile.lng,
    )
