"""JWT verifier, tool schemas, and structured tool error tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
import pytest
from mcp.server.auth.provider import AccessToken

from app.mcp_server.auth import JwtTokenVerifier
from app.mcp_server.client import CommerceAPIError, CommerceClient
from app.core.config import settings
from app.mcp_server.main import create_server
from app.mcp_server import tools as tool_module

mcp, _commerce_client = create_server()

REQUIRED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def make_token(*, scope: str = "eval mcp user", minutes: int = 30, tv: int = 1) -> str:
    now = datetime.now(tz=timezone.utc)
    return jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=minutes)).timestamp()),
            "scope": scope,
            "jti": str(uuid.uuid4()),
            "tv": tv,
            "typ": "access",
            "iss": "twiggy-genie",
        },
        settings.JWT_SECRET,
        algorithm=settings.JWT_ALG,
    )


@pytest.mark.asyncio
async def test_jwt_verifier_accepts_mcp_scope_and_rejects_invalid():
    verifier = JwtTokenVerifier()
    token = make_token()
    access = await verifier.verify_token(token)
    assert access is not None
    assert isinstance(access, AccessToken)
    assert access.scopes == ["eval", "mcp", "user"]
    assert access.subject == access.client_id
    assert access.token == token

    assert await verifier.verify_token("garbage") is None
    assert await verifier.verify_token(make_token(minutes=-5)) is None
    assert await verifier.verify_token(make_token(scope="user")) is None
    bad_sig = jwt.encode(
        {"sub": str(uuid.uuid4()), "scope": "mcp"},
        "wrong-secret-that-is-at-least-32-characters-long",
        algorithm="HS256",
    )
    assert await verifier.verify_token(bad_sig) is None


@pytest.mark.asyncio
async def test_all_eight_tools_have_typed_schemas_and_no_user_id():
    registered = await mcp.list_tools()
    assert {t.name for t in registered} == REQUIRED_TOOLS
    for t in registered:
        assert t.description
        assert t.input_schema is not None
        assert t.output_schema is not None
        assert "user_id" not in (t.input_schema.get("properties") or {})

    by_name = {t.name: t for t in registered}
    assert set(by_name["place_order"].input_schema["properties"]) == {
        "confirmation_id",
        "high_value_acknowledged",
    }
    assert "confirmation_id" in by_name["preview_order"].output_schema["properties"]
    assert "requires_high_value_ack" in by_name["preview_order"].output_schema["properties"]

    for name in ("place_order", "track_order", "cancel_order"):
        snapshot = by_name[name].output_schema["$defs"]["OrderItemSnapshot"]
        assert "allergens_complete" in snapshot["properties"]
        assert snapshot["properties"]["allergens_complete"]["type"] == "boolean"
        assert "allergens_complete" in snapshot["required"]


@pytest.mark.asyncio
async def test_commerce_client_maps_structured_errors():
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer test-token"
        return httpx.Response(
            422,
            json={
                "error": {
                    "code": "safety_violation",
                    "message": "Dish violates diet",
                    "details": {"dish_id": "D0002"},
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = CommerceClient(base_url="http://commerce.test", http_client=http)
        with pytest.raises(CommerceAPIError) as exc:
            await client.request(method="POST", path="/api/cart/items", token="test-token", json_body={})
        assert exc.value.status_code == 422
        assert exc.value.code == "safety_violation"
        assert exc.value.details == {"dish_id": "D0002"}


@pytest.mark.asyncio
async def test_tools_forward_bearer_and_return_structured_errors(monkeypatch):
    token = make_token()
    access = AccessToken(token=token, client_id="u", scopes=["mcp"])
    monkeypatch.setattr(tool_module, "get_access_token", lambda: access)

    calls: list[dict[str, Any]] = []

    class FakeClient:
        async def request(self, **kwargs):
            calls.append(kwargs)
            if kwargs["path"] == "/api/cart":
                return {
                    "cart_id": None,
                    "restaurant_id": None,
                    "items": [],
                    "subtotal_inr": "0.00",
                    "delivery_fee_inr": "0.00",
                    "total_inr": "0.00",
                    "requires_high_value_ack": False,
                    "threshold_inr": "2000.00",
                    "snapshot_hash": None,
                    "updated_at": None,
                }
            raise CommerceAPIError(
                status_code=422,
                code="safety_violation",
                message="Blocked by diet rules",
                details={"violations": ["diet_conflict"]},
            )

    from app.mcp_server.tools import register_tools

    # Register on a fresh MCPServer to avoid duplicate tool warnings.
    from mcp.server import MCPServer

    server = MCPServer("Test")
    register_tools(server, FakeClient())
    registered = await server.list_tools()
    assert len(registered) == 8

    tool = await server.call_tool("view_cart", {})
    assert tool.structured_content["ok"] is True
    assert calls[-1]["token"] == token
    assert calls[-1]["path"] == "/api/cart"

    err = await server.call_tool("add_to_cart", {"dish_id": "D0002", "quantity": 1})
    assert err.structured_content["ok"] is False
    assert err.structured_content["error"]["code"] == "safety_violation"
    assert err.structured_content["error"]["details"]["violations"] == ["diet_conflict"]


@pytest.mark.asyncio
async def test_tools_reject_missing_bearer(monkeypatch):
    monkeypatch.setattr(tool_module, "get_access_token", lambda: None)
    result = await mcp.call_tool("view_cart", {})
    assert result.structured_content["ok"] is False
    assert result.structured_content["error"]["code"] == "unauthenticated"
