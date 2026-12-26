"""MCP Streamable HTTP gateway for the user-scoped bearer token.

Wraps the official MCP Python SDK and returns parsed structured_content dicts.
`place_order` is hard-blocked from LLM/tool-agent usage; only the deterministic
confirmation gate may authorize that call.
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Protocol

from langgraph.config import get_stream_writer
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from app.core.config import settings
from app.genie.events import emit_event, tool_call_event, tool_result_event

LLM_TOOL_NAMES = (
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "track_order",
    "cancel_order",
)
ALL_TOOL_NAMES = LLM_TOOL_NAMES + ("place_order",)


class McpToolError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        status_code: int = 500,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        self.status_code = status_code

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "status_code": self.status_code,
            "details": self.details,
        }


class McpClient(Protocol):
    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        call_id: str | None = None,
        allow_place_order: bool = False,
    ) -> dict[str, Any]: ...

    async def list_tools(self) -> list[dict[str, Any]]: ...


def _strip_untrusted_description(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: _strip_untrusted_description(v)
            for k, v in obj.items()
            if k != "description"
        }
    if isinstance(obj, list):
        return [_strip_untrusted_description(v) for v in obj]
    return obj


def _compact_restaurant(r: dict[str, Any]) -> dict[str, Any]:
    keep = ("id","name","city","cuisine","rating","is_open","is_currently_open","safe_dish_count")
    out = {k: r.get(k) for k in keep if k in r}
    eta = r.get("eta")
    if isinstance(eta, dict) and eta.get("eta_minutes") is not None:
        out["eta_minutes"] = eta.get("eta_minutes")
    return out


def _compact_dish(d: dict[str, Any]) -> dict[str, Any]:
    keep = ("id","name","veg_type","jain_friendly","spice_level","allergens","allergens_complete","price_inr","allowed_for_user","violations")
    out = {k: d.get(k) for k in keep if k in d}
    eta = d.get("eta")
    if isinstance(eta, dict) and eta.get("eta_minutes") is not None:
        out["eta_minutes"] = eta.get("eta_minutes")
    return out


def _dish_matches_constraints(d: dict[str, Any], constraints: dict[str, Any] | None) -> bool:
    c = constraints or {}
    if not d.get("allowed_for_user", False):
        return False
    tokens = [str(t).lower() for t in (c.get("dish_tokens") or []) if str(t).strip()]
    name = str(d.get("name") or "").lower()
    if tokens and not any(t in name for t in tokens):
        return False
    max_price = c.get("max_price")
    if max_price is not None:
        try:
            if float(d.get("price_inr") or 0) > float(max_price):
                return False
        except Exception:
            pass
    max_eta = c.get("max_eta")
    eta = d.get("eta") or {}
    eta_min = eta.get("eta_minutes") if isinstance(eta, dict) else None
    if max_eta is not None and eta_min is not None:
        try:
            if int(eta_min) > int(max_eta):
                return False
        except Exception:
            pass
    spice = c.get("spice_level")
    if spice is not None:
        try:
            if int(d.get("spice_level") or 0) < int(spice):
                return False
        except Exception:
            pass
    return True


def summarize_tool_result(name: str, data: dict[str, Any], *, constraints: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a compact structured summary; never echo untrusted descriptions."""
    cleaned = _strip_untrusted_description(data)
    summary: dict[str, Any] = {"ok": bool(cleaned.get("ok", True))}
    if name == "search_restaurants":
        restaurants = cleaned.get("restaurants") or []
        summary["restaurants"] = [_compact_restaurant(r) for r in restaurants[:8]]
        summary["count"] = len(restaurants)
        if len(restaurants) > 8:
            summary["truncated"] = True
    elif name == "get_menu":
        restaurant = cleaned.get("restaurant") or {}
        summary["restaurant"] = _compact_restaurant(restaurant) if isinstance(restaurant, dict) else restaurant
        dishes = cleaned.get("dishes") or []
        matched = [d for d in dishes if _dish_matches_constraints(d, constraints)]
        selected = matched if matched else [d for d in dishes if d.get("allowed_for_user", False)]
        if not selected:
            selected = dishes
        summary["dishes"] = [_compact_dish(d) for d in selected[:8]]
        summary["safe_dish_count"] = cleaned.get("safe_dish_count")
        summary["count"] = len(dishes)
        summary["matched_count"] = len(matched)
        summary["returned_count"] = min(len(selected), 8)
        if len(selected) > 8 or (matched and len(matched) < len(dishes)):
            summary["filtered"] = True
    elif name in {"add_to_cart", "view_cart"}:
        cart = cleaned.get("cart") or {}
        if isinstance(cart, dict):
            items = cart.get("items") or []
            summary["cart"] = {
                "cart_id": cart.get("cart_id"),
                "restaurant_id": cart.get("restaurant_id"),
                "items": [
                    {k: i.get(k) for k in ("dish_id","name","quantity","unit_price_inr","line_total_inr","allowed_for_user","violations") if k in i}
                    for i in items[:10]
                ],
                "subtotal_inr": cart.get("subtotal_inr"),
                "delivery_fee_inr": cart.get("delivery_fee_inr"),
                "total_inr": cart.get("total_inr"),
                "requires_high_value_ack": cart.get("requires_high_value_ack"),
                "threshold_inr": cart.get("threshold_inr"),
                "snapshot_hash": cart.get("snapshot_hash"),
            }
        else:
            summary["cart"] = cart
    elif name == "preview_order":
        items = cleaned.get("items") or []
        summary.update(
            {
                k: cleaned.get(k)
                for k in (
                    "confirmation_id",
                    "expires_at",
                    "subtotal_inr",
                    "delivery_fee_inr",
                    "total_inr",
                    "requires_high_value_ack",
                    "threshold_inr",
                    "eta_minutes",
                    "travel_unknown",
                    "preview",
                    "snapshot_hash",
                )
                if k in cleaned
            }
        )
        summary["items"] = [
            {k: i.get(k) for k in ("dish_id","name","quantity","unit_price_inr","line_total_inr","allowed_for_user","violations") if k in i}
            for i in items[:10]
        ]
    elif name in {"place_order", "track_order", "cancel_order"}:
        order = cleaned.get("order") or {}
        if isinstance(order, dict):
            items = order.get("items") or []
            summary["order"] = {
                **{k: order.get(k) for k in ("id","restaurant_id","restaurant_name","status","subtotal_inr","delivery_fee_inr","total_inr","eta_minutes","high_value_acknowledged","placed_at") if k in order},
                "items": [
                    {k: i.get(k) for k in ("dish_id","dish_name","quantity","unit_price_inr","line_total_inr") if k in i}
                    for i in items[:10]
                ],
            }
        else:
            summary["order"] = order
    return summary


def _stream_writer():
    try:
        return get_stream_writer()
    except Exception:
        return None


class McpGateway:
    """Async context manager holding one authenticated MCP client session."""

    def __init__(
        self,
        token: str,
        *,
        url: str | None = None,
        config: dict[str, Any] | None = None,
        allow_place_order: bool = False,
    ) -> None:
        self.token = token
        self.url = url or settings.MCP_URL
        self.config = config or {}
        self.allow_place_order = allow_place_order
        self.tool_trace: list[dict[str, Any]] = []
        self._http_client = None
        self._session: ClientSession | None = None
        self._stack = None

    async def __aenter__(self) -> "McpGateway":
        http_cm = create_mcp_http_client(
            headers={"Authorization": f"Bearer {self.token}"}
        )
        self._http_client = await http_cm.__aenter__()
        transport_cm = streamable_http_client(
            self.url, http_client=self._http_client
        )
        read, write = await transport_cm.__aenter__()
        session = ClientSession(read, write)
        await session.__aenter__()
        await session.initialize()
        self._session = session
        self._transport_cm = transport_cm
        self._http_cm = http_cm
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        try:
            if self._session is not None:
                await self._session.__aexit__(exc_type, exc, tb)
        finally:
            try:
                await self._transport_cm.__aexit__(exc_type, exc, tb)
            finally:
                await self._http_cm.__aexit__(exc_type, exc, tb)
        self._session = None

    async def list_tools(self) -> list[dict[str, Any]]:
        if self._session is None:
            raise McpToolError("mcp_not_connected", "MCP session is not initialized")
        tools = await self._session.list_tools()
        return [
            {
                "name": t.name,
                "description": t.description or "",
                "inputSchema": t.inputSchema,
            }
            for t in tools.tools
        ]

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        call_id: str | None = None,
        allow_place_order: bool = False,
    ) -> dict[str, Any]:
        if name == "place_order" and not (allow_place_order or self.allow_place_order):
            raise McpToolError(
                code="confirmation_required",
                message="place_order is blocked outside the deterministic confirmation gate",
                status_code=403,
            )
        if name not in ALL_TOOL_NAMES:
            raise McpToolError(
                code="unknown_tool",
                message=f"Unknown MCP tool: {name}",
                status_code=400,
            )
        if self._session is None:
            raise McpToolError("mcp_not_connected", "MCP session is not initialized")

        call_id = call_id or uuid.uuid4().hex
        args = dict(arguments or {})
        writer = _stream_writer()
        emit_event(
            "tool_call",
            tool_call_event(call_id, name, args),
            config=self.config,
            writer=writer,
        )
        start = time.perf_counter()
        try:
            result = await self._session.call_tool(name, args)
            data = getattr(result, "structured_content", None)
            if not isinstance(data, dict):
                raise McpToolError(
                    code="invalid_tool_result",
                    message=f"Tool {name} returned no structured_content",
                    status_code=502,
                )
            if data.get("ok") is False:
                err = data.get("error") or {}
                raise McpToolError(
                    code=str(err.get("code") or "tool_error"),
                    message=str(err.get("message") or f"Tool {name} failed"),
                    details=err.get("details") or {},
                    status_code=int(err.get("status_code") or 500),
                )
        except McpToolError as exc:
            duration_ms = int((time.perf_counter() - start) * 1000)
            error = exc.as_dict()
            self.tool_trace.append(
                {"id": call_id, "name": name, "arguments": args, "ok": False, "error": error, "duration_ms": duration_ms}
            )
            emit_event(
                "tool_result",
                tool_result_event(call_id, name, False, error, {}, duration_ms),
                config=self.config,
                writer=writer,
            )
            raise
        except Exception as exc:
            duration_ms = int((time.perf_counter() - start) * 1000)
            error = McpToolError(
                code="mcp_transport_error",
                message=f"MCP call to {name} failed: {exc}",
                status_code=502,
            ).as_dict()
            self.tool_trace.append(
                {"id": call_id, "name": name, "arguments": args, "ok": False, "error": error, "duration_ms": duration_ms}
            )
            emit_event(
                "tool_result",
                tool_result_event(call_id, name, False, error, {}, duration_ms),
                config=self.config,
                writer=writer,
            )
            raise McpToolError(
                code=error["code"],
                message=error["message"],
                details=error["details"],
                status_code=error["status_code"],
            ) from exc

        duration_ms = int((time.perf_counter() - start) * 1000)
        summary = summarize_tool_result(name, data)
        self.tool_trace.append(
            {"id": call_id, "name": name, "arguments": args, "ok": True, "error": None, "duration_ms": duration_ms}
        )
        emit_event(
            "tool_result",
            tool_result_event(call_id, name, True, None, summary, duration_ms),
            config=self.config,
            writer=writer,
        )
        return data
