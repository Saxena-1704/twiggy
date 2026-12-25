"""User creation, authentication, and eval-token issuance."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import (
    ALLOWED_ALLERGENS,
    ALLOWED_DIETS,
    CITY_CENTROIDS,
    normalize_city,
    settings,
)
from app.core.errors import DomainError
from app.core.security import create_access_token, hash_password, verify_password
from app.models.enums import Diet
from app.models.user import Address, Allergen, User, UserAllergen, UserProfile

ALLERGEN_DISPLAY_NAMES = {
    "dairy": "Dairy",
    "gluten": "Gluten",
    "soy": "Soy",
    "peanut": "Peanut",
    "tree_nut": "Tree Nut",
    "egg": "Egg",
    "shellfish": "Shellfish",
}


def normalize_allergens(values: list[str] | None) -> list[str]:
    """Normalize and validate allergen codes; reject unknown codes (no silent guesses)."""
    if values is None:
        return []
    normalized: list[str] = []
    for raw in values:
        code = str(raw).strip().lower().replace(" ", "_")
        aliases = {
            "peanuts": "peanut",
            "groundnut": "peanut",
            "tree_nuts": "tree_nut",
            "nuts": "tree_nut",
            "soya": "soy",
            "eggs": "egg",
            "shell_fish": "shellfish",
        }
        code = aliases.get(code, code)
        if code not in ALLOWED_ALLERGENS:
            raise DomainError(
                status_code=422,
                code="invalid_allergen",
                message=f"Unsupported allergen: {raw}",
                details={"allergen": raw, "allowed": sorted(ALLOWED_ALLERGENS)},
            )
        if code not in normalized:
            normalized.append(code)
    return normalized


def validate_profile_input(
    *, diet: str, city: str, allergens: list[str] | None, budget: Decimal | None
) -> tuple[Diet, list[str], str, Decimal | None]:
    diet_value = str(diet).strip().lower()
    if diet_value not in ALLOWED_DIETS:
        raise DomainError(
            status_code=422,
            code="invalid_diet",
            message=f"Unsupported diet: {diet}",
            details={"diet": diet, "allowed": sorted(ALLOWED_DIETS)},
        )
    canonical_city = normalize_city(city)
    if canonical_city is None:
        raise DomainError(
            status_code=422,
            code="invalid_city",
            message=f"Unsupported city: {city}",
            details={"city": city, "allowed": sorted(set(CITY_CENTROIDS))},
        )
    if budget is not None and budget < 0:
        raise DomainError(
            status_code=422, code="invalid_budget", message="Budget cannot be negative"
        )
    return Diet(diet_value), normalize_allergens(allergens), canonical_city, budget


def _ensure_allergens_exist(db: Session) -> None:
    existing = set(db.scalars(select(Allergen.code)).all())
    for code, display in ALLERGEN_DISPLAY_NAMES.items():
        if code not in existing:
            db.add(Allergen(code=code, display_name=display))
    db.flush()


def _build_user(
    db: Session,
    *,
    email: str | None,
    password: str | None,
    diet: Diet,
    city: str,
    allergens: list[str],
    budget: Decimal | None,
    is_eval_user: bool,
) -> User:
    _ensure_allergens_exist(db)
    lat, lng = CITY_CENTROIDS[city]
    address_line = f"City Center, {city}"
    user = User(
        email=email,
        password_hash=hash_password(password) if password else None,
        token_version=1,
        is_eval_user=is_eval_user,
    )
    db.add(user)
    db.flush()

    db.add(
        UserProfile(
            user_id=user.id,
            diet=diet,
            city=city,
            default_budget_inr=budget,
            address_line=address_line,
            lat=lat,
            lng=lng,
        )
    )
    db.add(
        Address(
            user_id=user.id,
            label="Default",
            line1=address_line,
            city=city,
            lat=lat,
            lng=lng,
            is_default=True,
        )
    )
    for code in allergens:
        db.add(UserAllergen(user_id=user.id, allergen_code=code))
    db.flush()
    return user


def create_eval_user(
    db: Session,
    *,
    diet: str,
    allergens: list[str] | None,
    city: str,
    budget: Decimal | None = None,
) -> tuple[User, str]:
    """Create a fresh eval user+profile+address snapshot and return its bearer token."""
    diet_enum, clean_allergens, canonical_city, clean_budget = validate_profile_input(
        diet=diet, city=city, allergens=allergens, budget=budget
    )
    user = _build_user(
        db,
        email=f"eval-{uuid.uuid4()}@eval.twiggy.local",
        password=None,
        diet=diet_enum,
        city=canonical_city,
        allergens=clean_allergens,
        budget=clean_budget,
        is_eval_user=True,
    )
    db.commit()
    token = create_access_token(
        user_id=user.id,
        token_version=user.token_version,
        is_eval_user=True,
        expires_minutes=settings.EVAL_TOKEN_EXP_MINUTES,
    )
    return user, token


def signup(
    db: Session,
    *,
    email: str,
    password: str,
    diet: str = "veg",
    city: str = "Bengaluru",
    allergens: list[str] | None = None,
    budget: Decimal | None = None,
) -> tuple[User, str]:
    clean_email = email.strip().lower()
    if not clean_email or "@" not in clean_email:
        raise DomainError(status_code=422, code="invalid_email", message="Invalid email")
    if len(password) < 8:
        raise DomainError(
            status_code=422, code="weak_password", message="Password must be at least 8 characters"
        )
    existing = db.scalar(select(User).where(User.email == clean_email))
    if existing is not None:
        raise DomainError(status_code=409, code="email_exists", message="Email already registered")

    diet_enum, clean_allergens, canonical_city, clean_budget = validate_profile_input(
        diet=diet, city=city, allergens=allergens, budget=budget
    )
    user = _build_user(
        db,
        email=clean_email,
        password=password,
        diet=diet_enum,
        city=canonical_city,
        allergens=clean_allergens,
        budget=clean_budget,
        is_eval_user=False,
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise DomainError(
            status_code=409, code="email_exists", message="Email already registered"
        ) from exc
    token = create_access_token(user_id=user.id, token_version=user.token_version)
    return user, token


def login(db: Session, *, email: str, password: str) -> tuple[User, str]:
    clean_email = email.strip().lower()
    user = db.scalar(select(User).where(User.email == clean_email))
    if user is None or not verify_password(password, user.password_hash):
        raise DomainError(
            status_code=401, code="invalid_credentials", message="Invalid email or password"
        )
    if not user.is_active:
        raise DomainError(status_code=403, code="user_inactive", message="User is inactive")
    token = create_access_token(
        user_id=user.id,
        token_version=user.token_version,
        is_eval_user=user.is_eval_user,
    )
    return user, token
