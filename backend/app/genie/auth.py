"""Bearer JWT authentication validated against the shared backend secret.

Identity is derived exclusively from the signed token. No user_id or role from
request bodies, tool calls, or LLM output is ever trusted.
"""

from __future__ import annotations

import uuid

import jwt
from fastapi import Header, HTTPException, status

from app.core.config import settings

DIET_VALUES = frozenset({"veg", "jain", "eggetarian", "nonveg"})


class AuthError(Exception):
    def __init__(self, code: str = "unauthorized", message: str = "Invalid bearer token"):
        super().__init__(message)
        self.code = code
        self.message = message


def decode_access_token(token: str) -> dict:
    """Validate signature, expiry, issuer, claims, and required 'mcp' scope."""
    payload = jwt.decode(
        token,
        settings.JWT_SECRET,
        algorithms=[settings.JWT_ALG],
        options={"require": ["sub", "iat", "exp", "jti", "tv", "scope"]},
        issuer="twiggy-genie",
    )
    if payload.get("typ") != "access":
        raise AuthError(message="Unexpected token type")
    try:
        user_uuid = uuid.UUID(str(payload["sub"]))
        int(payload["tv"])
    except (ValueError, TypeError) as exc:
        raise AuthError(message="Invalid sub or tv claim") from exc

    scope_claim = payload.get("scope")
    if isinstance(scope_claim, str):
        scopes = set(scope_claim.split())
    elif isinstance(scope_claim, list):
        scopes = {str(s) for s in scope_claim}
    else:
        scopes = set()
    if "mcp" not in scopes:
        raise AuthError(code="insufficient_scope", message="Token lacks mcp scope")
    return {**payload, "user_id": str(user_uuid)}


def user_id_from_authorization(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AuthError(message="Missing bearer token")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise AuthError(message="Missing bearer token")
    try:
        return str(decode_access_token(token)["user_id"])
    except jwt.PyJWTError as exc:
        raise AuthError(message=f"Invalid bearer token: {exc}") from exc


def get_authenticated_user_id(authorization: str | None = Header(default=None)) -> str:
    """FastAPI dependency returning the authenticated user's UUID string."""
    try:
        return user_id_from_authorization(authorization)
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": exc.code, "message": exc.message},
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
