"""FastAPI dependencies: DB session, bearer JWT authentication, user context."""

from __future__ import annotations

import uuid

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import DomainError
from app.core.security import decode_access_token, scopes_from_claim
from app.db.session import get_db
from app.models.user import User
from app.services.user_context import UserContext, build_user_context

bearer_scheme = HTTPBearer(auto_error=True, scheme_name="Bearer")


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    try:
        payload = decode_access_token(credentials.credentials)
    except jwt.PyJWTError as exc:
        raise DomainError(
            status_code=401, code="invalid_token", message="Invalid or expired bearer token"
        ) from exc
    if "mcp" not in scopes_from_claim(payload.get("scope")):
        raise DomainError(
            status_code=401, code="invalid_token", message="Token lacks required scope"
        )
    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except ValueError as exc:
        raise DomainError(status_code=401, code="invalid_token", message="Invalid token subject") from exc
    user = db.get(User, user_id)
    if user is None or not user.is_active or user.token_version != int(payload["tv"]):
        raise DomainError(
            status_code=401, code="token_revoked", message="Token is no longer valid for this user"
        )
    return user


def get_user_context(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> UserContext:
    return build_user_context(db, user)
