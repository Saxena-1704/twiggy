"""Mandatory evaluation token endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.auth import EvalTokenRequest, EvalTokenResponse
from app.services.auth_service import create_eval_user

router = APIRouter(prefix="/api/eval", tags=["eval"])


@router.post("/token", response_model=EvalTokenResponse)
def eval_token_route(
    payload: EvalTokenRequest, response: Response, db: Session = Depends(get_db)
):
    """Create a fresh user+profile+address snapshot and return a bearer token for MCP."""
    _user, token = create_eval_user(
        db,
        diet=payload.diet,
        allergens=payload.allergens,
        city=payload.city,
        budget=payload.budget,
    )
    response.headers["Cache-Control"] = "no-store"
    return EvalTokenResponse(token=token)
