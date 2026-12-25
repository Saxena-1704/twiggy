"""Auth and eval-token request/response schemas."""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from pydantic import Field

from app.schemas.common import APIModel


class SignupRequest(APIModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    diet: str = "veg"
    city: str = "Bengaluru"
    allergens: list[str] = Field(default_factory=list)
    budget: Decimal | None = Field(default=None, ge=0)


class LoginRequest(APIModel):
    email: str
    password: str


class UserInfo(APIModel):
    id: UUID
    email: str | None
    is_eval_user: bool
    token_version: int


class TokenResponse(APIModel):
    token: str
    user: UserInfo


class EvalTokenRequest(APIModel):
    diet: str
    allergens: list[str] = Field(default_factory=list)
    city: str
    budget: Decimal | None = Field(default=None, ge=0)


class EvalTokenResponse(APIModel):
    token: str
