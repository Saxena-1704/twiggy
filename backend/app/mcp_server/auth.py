"""Bearer JWT verification for MCP Streamable HTTP requests.

Identity is derived from the signed token. Revocation (users.token_version) is
enforced authoritatively by the Commerce API, which receives the same bearer
token on every tool call; the MCP server never bypasses the Commerce API.
"""

from __future__ import annotations

import uuid
from typing import Any

import jwt
from mcp.server.auth.provider import AccessToken, TokenVerifier

from app.core.config import settings


def decode_bearer(token: str) -> dict[str, Any]:
    payload = jwt.decode(
        token,
        settings.JWT_SECRET,
        algorithms=[settings.JWT_ALG],
        options={"require": ["sub", "iat", "exp", "jti", "tv", "scope"]},
        issuer="twiggy-genie",
    )
    if payload.get("typ") != "access":
        raise jwt.PyJWTError("Unexpected token type")
    uuid.UUID(str(payload["sub"]))
    int(payload["tv"])
    return payload


def scopes_from_claim(scope: str | list[str] | None) -> list[str]:
    if isinstance(scope, list):
        return [str(s) for s in scope]
    if isinstance(scope, str):
        return [s for s in scope.split() if s]
    return []


class JwtTokenVerifier(TokenVerifier):
    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            payload = decode_bearer(token)
        except jwt.PyJWTError:
            return None
        scopes = scopes_from_claim(payload.get("scope"))
        if "mcp" not in scopes:
            return None
        subject = str(payload["sub"])
        return AccessToken(
            token=token,
            client_id=subject,
            scopes=scopes,
            subject=subject,
            expires_at=int(payload["exp"]),
            claims={
                "tv": int(payload["tv"]),
                "jti": payload["jti"],
                "scope": payload["scope"],
            },
        )
