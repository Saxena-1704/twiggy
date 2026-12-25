"""JWT creation/validation and password hashing."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from pwdlib import PasswordHash

from app.core.config import settings

_password_hash = PasswordHash.recommended()

TOKEN_TYPE = "access"
DEFAULT_SCOPE = "mcp user"
EVAL_SCOPE = "eval mcp user"


def hash_password(password: str) -> str:
    return _password_hash.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    if not password_hash:
        return False
    try:
        return _password_hash.verify(password, password_hash)
    except Exception:
        return False


def create_access_token(
    *,
    user_id: uuid.UUID,
    token_version: int,
    is_eval_user: bool = False,
    expires_minutes: int | None = None,
) -> str:
    """Create a signed HS256 bearer token. Identity is derived only from this token."""
    now = datetime.now(tz=timezone.utc)
    minutes = expires_minutes or (
        settings.EVAL_TOKEN_EXP_MINUTES if is_eval_user else settings.JWT_EXP_MINUTES
    )
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=minutes)).timestamp()),
        "scope": EVAL_SCOPE if is_eval_user else DEFAULT_SCOPE,
        "jti": str(uuid.uuid4()),
        "tv": token_version,
        "typ": TOKEN_TYPE,
        "iss": "twiggy-genie",
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALG)


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate signature, expiry, algorithm, and required claims."""
    payload = jwt.decode(
        token,
        settings.JWT_SECRET,
        algorithms=[settings.JWT_ALG],
        options={"require": ["sub", "iat", "exp", "jti", "tv", "scope"]},
        issuer="twiggy-genie",
    )
    if payload.get("typ") != TOKEN_TYPE:
        raise jwt.PyJWTError("Unexpected token type")
    try:
        uuid.UUID(str(payload["sub"]))
        int(payload["tv"])
    except (ValueError, TypeError) as exc:
        raise jwt.PyJWTError("Invalid sub or tv claim") from exc
    return payload


def scopes_from_claim(scope: str | list[str] | None) -> list[str]:
    if isinstance(scope, list):
        return [str(s) for s in scope]
    if isinstance(scope, str):
        return [s for s in scope.split() if s]
    return []
