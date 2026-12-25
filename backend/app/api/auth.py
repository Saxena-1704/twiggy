"""Authentication routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.schemas.auth import LoginRequest, SignupRequest, TokenResponse, UserInfo
from app.services.auth_service import login, signup

router = APIRouter(prefix="/api", tags=["auth"])


@router.post("/auth/signup", response_model=TokenResponse, status_code=201)
def signup_route(payload: SignupRequest, response: Response, db: Session = Depends(get_db)):
    user, token = signup(
        db,
        email=payload.email,
        password=payload.password,
        diet=payload.diet,
        city=payload.city,
        allergens=payload.allergens,
        budget=payload.budget,
    )
    response.headers["Cache-Control"] = "no-store"
    return TokenResponse(token=token, user=UserInfo.model_validate(user))


@router.post("/auth/login", response_model=TokenResponse)
def login_route(payload: LoginRequest, response: Response, db: Session = Depends(get_db)):
    user, token = login(db, email=payload.email, password=payload.password)
    response.headers["Cache-Control"] = "no-store"
    return TokenResponse(token=token, user=UserInfo.model_validate(user))


@router.get("/me", response_model=UserInfo)
def me_route(user=Depends(get_current_user)):
    """Lightweight token introspection (used to confirm token_version at MCP boundary)."""
    return UserInfo.model_validate(user)
