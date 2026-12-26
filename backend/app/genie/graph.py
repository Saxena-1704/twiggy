"""LangGraph orchestration for Genie.

The LLM is a conversational decision-maker only. Identity comes from the bearer
token, safety/pricing/confirmation/order state come from the Commerce API via MCP,
and order placement is a deterministic confirmation-gated node.

InMemorySaver checkpoints are keyed by `f"{user_id}:{conversation_id}"` so
multi-turn conversation, cart state, and pending previews survive across turns
within one process. A service restart clears in-memory checkpoints; external
persistence is out of scope for this standalone service.
"""

from __future__ import annotations

import json
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from langchain_core.runnables import RunnableConfig

import httpx
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.core.config import settings
from app.genie.events import (
    CUSTOM_EVENT_KEY,
    ListEventSink,
    cart_event,
    clarification_event,
    emit_event,
    error_event,
    order_event,
    preview_event,
    token_event,
)
from app.genie.intent import extract_constraints as extract_message_constraints
from app.genie.llm import get_chat_model
from app.genie.mcp_client import McpClient, McpGateway, McpToolError, summarize_tool_result
from app.genie.prompt import SYSTEM_PROMPT, build_system_context, format_untrusted
from app.genie.state import GenieState
from app.genie.tools import build_llm_tools

MAX_TOOL_ITERATIONS = 8


def thread_config(user_id: str, conversation_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": f"{user_id}:{conversation_id}"}}


@asynccontextmanager
async def acquire_gateway(access_token: str, config: RunnableConfig) -> AsyncIterator[McpClient]:
    """Use an injected gateway (tests) or open one authenticated MCP session."""
    configurable = config.get("configurable", {})
    direct = configurable.get("gateway")
    if direct is not None:
        yield direct
        return
    factory = configurable.get("gateway_factory")
    if factory is not None:
        async with factory(access_token, config) as gw:
            yield gw
        return
    async with McpGateway(access_token, config=config) as gw:
        yield gw


def _emitter(config: RunnableConfig):
    writer = None
    try:
        writer = get_stream_writer()
    except Exception:
        writer = None

    def _emit(event_type: str, payload: dict[str, Any]) -> None:
        emit_event(event_type, payload, config=config, writer=writer)

    return _emit


def _stream_text(text: str, config: RunnableConfig) -> None:
    emit = _emitter(config)
    for piece in re.findall(r"\S+\s*", str(text or "")):
        emit("token", token_event(piece))


def _emit_preview_once(preview: dict[str, Any], config: RunnableConfig) -> None:
    """Emit a preview frame once per confirmation_id per request."""
    configurable = config.setdefault("configurable", {})
    emitted: set[str] = configurable.setdefault("emitted_previews", set())
    cid = str(preview.get("confirmation_id") or "")
    if cid and cid not in emitted:
        emitted.add(cid)
        _emitter(config)("preview", preview_event(preview))


def _preview_from_result(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "confirmation_id": str(data.get("confirmation_id") or ""),
        "expires_at": data.get("expires_at"),
        "preview": data.get("preview"),
        "items": data.get("items") or [],
        "subtotal_inr": data.get("subtotal_inr"),
        "delivery_fee_inr": data.get("delivery_fee_inr"),
        "total_inr": data.get("total_inr"),
        "requires_high_value_ack": bool(data.get("requires_high_value_ack", False)),
        "threshold_inr": data.get("threshold_inr"),
        "snapshot_hash": data.get("snapshot_hash"),
        "eta_minutes": data.get("eta_minutes"),
        "travel_unknown": bool(data.get("travel_unknown", False)),
    }


def _is_expired(preview: dict[str, Any] | None) -> bool:
    if not preview:
        return True
    expires_at = preview.get("expires_at")
    if not expires_at:
        return True
    try:
        exp = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
    except ValueError:
        return True
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    return exp <= datetime.now(tz=timezone.utc)


def _latest_human_text(state: GenieState) -> str:
    for msg in reversed(state.get("messages") or []):
        if getattr(msg, "type", None) == "human":
            return str(msg.content or "")
    return ""


def _unwrap_error(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, McpToolError):
        return exc.as_dict()
    return {"code": "internal_error", "message": str(exc), "status_code": 500, "details": {}}


async def load_profile(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    """Read-only profile fetch from the Commerce API using the user's bearer token."""
    configurable = config.get("configurable", {})
    token = configurable.get("access_token")
    if not token:
        err = error_event("unauthenticated", "Missing bearer token")
        _emitter(config)("error", err)
        return {"profile": {}, "error": err, "response_text": "I couldn't verify your session."}
    try:
        fetcher = configurable.get("profile_fetcher")
        if fetcher is not None:
            profile = await fetcher(token)
            return {"profile": profile, "user_id": state.get("user_id"), "error": None}
        async with httpx.AsyncClient(
            base_url=settings.COMMERCE_API_BASE_URL, timeout=10.0
        ) as client:
            resp = await client.get(
                "/api/profile", headers={"Authorization": f"Bearer {token}"}
            )
        if resp.status_code != 200:
            raise RuntimeError(f"Commerce API returned HTTP {resp.status_code}")
        profile = resp.json()
        return {"profile": profile, "user_id": state.get("user_id"), "error": None}
    except Exception as exc:
        err = error_event("profile_unavailable", f"Could not load your profile: {exc}")
        _emitter(config)("error", err)
        return {"profile": {}, "error": err, "response_text": "I couldn't load your profile right now."}


def extract_constraints(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    text = _latest_human_text(state)
    parsed = extract_message_constraints(text, state.get("profile") or {})
    clarification = None
    if parsed.get("is_vague"):
        clarification = (
            "What kind of food would you like? Tell me a dish, cuisine, restaurant, "
            "or budget and I'll find safe options for you."
        )
    return {"constraints": parsed, "clarification_question": clarification}


def route_request(state: GenieState) -> str:
    if state.get("error") or state.get("clarification_question"):
        return "respond"
    constraints = state.get("constraints") or {}
    if constraints.get("order_action"):
        return "order_action"
    if constraints.get("is_quantity_edit"):
        return "view_cart_check"
    if constraints.get("is_cart_view"):
        return "view_cart"
    return "tool_agent"


async def _do_view_cart(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    gateway = config.get("configurable", {}).get("gateway")
    if gateway is None:
        err = error_event("gateway_unavailable", "MCP gateway unavailable")
        _emitter(config)("error", err)
        return {"error": err, "response_text": "I couldn't reach the ordering service."}
    emit = _emitter(config)
    try:
        data = await gateway.call_tool("view_cart", {})
        if data.get("ok") is False:
            err_obj = data.get("error") or {}
            err = error_event(str(err_obj.get("code") or "tool_error"), str(err_obj.get("message") or "Failed to view cart"))
            emit("error", err)
            return {"error": err, "response_text": err["message"]}
        cart = data.get("cart") or {}
        emit("cart", cart_event(cart))
        items = list(cart.get("items") or [])
        summary = (
            f"Your cart has {len(items)} item(s), total Rs. {cart.get('total_inr', '0.00')}."
        )
        if state.get("constraints", {}).get("is_cart_view"):
            return {"cart_snapshot": cart, "response_text": summary}
        return {"cart_snapshot": cart, "response_text": ""}
    except McpToolError as exc:
        err = error_event(exc.code, exc.message)
        emit("error", err)
        return {"error": err, "response_text": exc.message}


async def view_cart(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    return await _do_view_cart(state, config)


async def view_cart_check(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    return await _do_view_cart(state, config)


def after_view_cart_check(state: GenieState) -> str:
    if state.get("error"):
        return "respond"
    items = (state.get("cart_snapshot") or {}).get("items") or []
    if not items:
        return "respond"
    return "tool_agent"


async def order_action(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    action = (state.get("constraints") or {}).get("order_action")
    text = _latest_human_text(state)
    m = re.search(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
        text,
        re.IGNORECASE,
    )
    if not m:
        question = "Please share the order ID you'd like to " + (
            "cancel." if action == "cancel" else "track."
        )
        _emitter(config)("clarification", clarification_event(question))
        _stream_text(question, config)
        return {"clarification_question": question}
    tool_name = "cancel_order" if action == "cancel" else "track_order"
    gateway = config.get("configurable", {}).get("gateway")
    emit = _emitter(config)
    try:
        data = await gateway.call_tool(tool_name, {"order_id": m.group(0)})
        if data.get("ok") is False:
            err_obj = data.get("error") or {}
            err = error_event(str(err_obj.get("code") or "tool_error"), str(err_obj.get("message") or "Tool failed"))
            emit("error", err)
            _stream_text(err["message"], config)
            return {"error": err, "response_text": err["message"]}
        order = data.get("order") or {}
        emit("order", order_event(order))
        verb = "cancelled" if action == "cancel" else "currently"
        response = (
            f"Order {order.get('id', '')} is {verb} {order.get('status', 'unknown')}, "
            f"total Rs. {order.get('total_inr', '0.00')}."
        )
        _stream_text(response, config)
        return {"order_result": order, "response_text": response}
    except McpToolError as exc:
        err = error_event(exc.code, exc.message)
        emit("error", err)
        _stream_text(exc.message, config)
        return {"error": err, "response_text": exc.message}


def _parse_tool_content(content: Any) -> dict[str, Any]:
    if isinstance(content, dict):
        return content
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            return {}
    return {}


def _compact_tool_content_for_llm(name: str, content: Any, constraints: dict[str, Any] | None = None) -> Any:
    raw = _parse_tool_content(content)
    if not isinstance(raw, dict):
        return content
    # Preserve compact, decision-relevant fields; avoid huge untrusted payloads.
    summary = summarize_tool_result(name, raw, constraints=constraints)
    # keep call/error metadata that helps the model reason
    for k in ("ok", "error", "hint", "note", "original_args", "effective_args", "empty_search_count", "call_id", "tool"):
        if k in raw and k not in summary:
            summary[k] = raw[k]
    return summary


def _prepare_messages(messages: list[Any], *, wrap_untrusted: bool, constraints: dict[str, Any] | None = None) -> list[Any]:
    # Keep only the latest tool result per tool name + recent non-tool context to control token growth.
    recent = messages[-12:]
    latest_tool_index: dict[str, int] = {}
    for i, msg in enumerate(recent):
        if isinstance(msg, ToolMessage):
            latest_tool_index[str(msg.name or "tool")] = i
    prepared: list[Any] = []
    for i, msg in enumerate(recent):
        if isinstance(msg, ToolMessage):
            name = str(msg.name or "tool")
            if latest_tool_index.get(name) != i:
                continue
            compact = _compact_tool_content_for_llm(name, msg.content, constraints=constraints)
            content = format_untrusted(name, compact) if wrap_untrusted else json.dumps(compact, ensure_ascii=False, default=str)
            prepared.append(ToolMessage(content=content, name=msg.name, tool_call_id=msg.tool_call_id))
        elif isinstance(msg, AIMessage):
            if msg.tool_calls:
                # keep tool-call intent but drop bulky reasoning/content
                prepared.append(AIMessage(content="", tool_calls=list(msg.tool_calls)))
            else:
                prepared.append(msg)
        else:
            prepared.append(msg)
    return prepared[-8:]


async def _stream_ai(bound: Any, chat_messages: list[Any]) -> tuple[AIMessage, dict[str, Any]]:
    """Stream an LLM response, returning the assembled message and usage metadata."""
    accumulated: Any = None
    usage: dict[str, Any] = {}
    async for chunk in bound.astream(chat_messages):
        accumulated = chunk if accumulated is None else accumulated + chunk
        meta = getattr(chunk, "usage_metadata", None)
        if isinstance(meta, dict) and meta:
            usage = meta
    if accumulated is None:
        return AIMessage(content=""), usage
    return AIMessage(
        content=accumulated.content or "",
        tool_calls=list(getattr(accumulated, "tool_calls", []) or []),
    ), usage


async def tool_agent(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    """LLM/stub tool-calling loop over the seven non-placement MCP tools."""
    gateway = config.get("configurable", {}).get("gateway")
    emit = _emitter(config)
    if gateway is None:
        err = error_event("gateway_unavailable", "MCP gateway unavailable")
        emit("error", err)
        _stream_text(err["message"], config)
        return {"error": err, "response_text": err["message"]}

    constraints = state.get("constraints") or {}
    profile = state.get("profile") or {}
    mode = config.get("configurable", {}).get("llm_mode") or settings.llm_mode
    llm = get_chat_model(
        mode=mode,
        constraints=constraints,
        profile=profile,
        cart_snapshot=state.get("cart_snapshot"),
    )
    tools = build_llm_tools(gateway, emit=emit, config=config)
    tools_by_name = {t.name: t for t in tools}
    bound = llm.bind_tools(tools)

    system_content = SYSTEM_PROMPT + "\n\n" + build_system_context(constraints, profile)
    chat_messages: list[Any] = [SystemMessage(content=system_content)] + _prepare_messages(
        state.get("messages") or [], wrap_untrusted=(mode == "groq"), constraints=constraints
    )

    tool_trace = list(state.get("tool_trace") or [])
    cart_snapshot = state.get("cart_snapshot")
    pending_preview: dict[str, Any] | None = None
    response_text = ""
    usage: dict[str, Any] = {}
    llm_calls = 0
    tool_call_count = 0
    last_tool_name: str | None = None
    preview_since_edit = False

    async def _execute(name: str, args: dict[str, Any], call_id: str) -> dict[str, Any]:
        nonlocal cart_snapshot, pending_preview, tool_call_count, last_tool_name, preview_since_edit
        tool_call_count += 1
        last_tool_name = name
        if name == "place_order":
            err = error_event("confirmation_required", "place_order is not callable by the agent")
            emit("error", err)
            return {"ok": False, "error": err}
        tool = tools_by_name.get(name)
        if tool is None:
            err = error_event("tool_not_allowed", f"Tool {name} is not available to the agent")
            emit("error", err)
            return {"ok": False, "error": err}
        try:
            result = await tool.ainvoke(args)
        except Exception as exc:
            err = _unwrap_error(exc)
            emit("error", error_event(err["code"], err["message"]))
            return {"ok": False, "error": err}
        if isinstance(result, dict) and result.get("ok") is False:
            err_obj = result.get("error") or {}
            emit("error", error_event(str(err_obj.get("code") or "tool_error"), str(err_obj.get("message") or "Tool failed")))
        if isinstance(result, dict) and result.get("ok", True):
            if isinstance(result.get("cart"), dict):
                cart_snapshot = result["cart"]
                emit("cart", cart_event(cart_snapshot))
            if name == "preview_order":
                pending_preview = _preview_from_result(result)
                preview_since_edit = True
                _emit_preview_once(pending_preview, config)
        tool_trace.append({"id": call_id, "name": name, "arguments": args, "ok": bool(result.get("ok", True)) if isinstance(result, dict) else False})
        return result

    seen_tool_calls: set[str] = set()
    empty_searches = 0

    def _tool_sig(name: str, args: dict[str, Any]) -> str:
        return name + ":" + json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)

    for iteration in range(MAX_TOOL_ITERATIONS):
        try:
            ai_message, iter_usage = await _stream_ai(bound, chat_messages)
        except Exception as exc:
            err = error_event("llm_error", f"Model request failed: {exc}")
            emit("error", err)
            response_text = "I couldn't process that request right now. Nothing was ordered."
            _stream_text(response_text, config)
            return {
                "response_text": response_text,
                "error": err,
                "llm_calls": llm_calls,
                "tool_call_count": tool_call_count,
                "tool_trace": tool_trace,
                "usage": usage,
            }
        llm_calls += 1
        if iter_usage:
            usage = iter_usage
        chat_messages.append(ai_message)
        calls = list(ai_message.tool_calls or [])
        if not calls:
            response_text = str(ai_message.content or "")
            return {
                "messages": [AIMessage(content=response_text)],
                "response_text": response_text,
                "tool_trace": tool_trace,
                "cart_snapshot": cart_snapshot,
                "pending_preview": pending_preview,
                "awaiting_confirmation": pending_preview is not None,
                "llm_calls": llm_calls,
                "tool_call_count": tool_call_count,
                "usage": usage,
            }
        for call in calls:
            name = str(call.get("name") or "")
            args = call.get("args") or {}
            call_id = str(call.get("id") or f"call_{iteration}")
            sig = _tool_sig(name, args)
            if sig in seen_tool_calls:
                result = {
                    "ok": False,
                    "error": {
                        "code": "duplicate_tool_call",
                        "message": "Identical tool call already executed in this turn. Broaden or change search filters instead of repeating the same call.",
                        "status_code": 400,
                        "details": {},
                    },
                    "hint": "Do not repeat the same search. Remove or relax non-essential filters (for example cuisine/dish-category guesses, max_price, or max_eta) one at a time while keeping required safety/location constraints.",
                }
            else:
                seen_tool_calls.add(sig)
                result = await _execute(name, args, call_id)
            if name == "add_to_cart":
                preview_since_edit = False
            if name == "search_restaurants" and isinstance(result, dict) and result.get("ok", True):
                restaurants = result.get("restaurants") or []
                if len(restaurants) == 0 and args.get("cuisine"):
                    relaxed = {k: v for k, v in args.items() if k != "cuisine"}
                    sig2 = _tool_sig(name, relaxed)
                    if sig2 not in seen_tool_calls:
                        seen_tool_calls.add(sig2)
                        relaxed_result = await _execute(name, relaxed, f"{call_id}_nocuisine")
                        if isinstance(relaxed_result, dict) and relaxed_result.get("ok", True) and (relaxed_result.get("restaurants") or []):
                            result = {
                                **relaxed_result,
                                "note": "Auto-relaxed cuisine filter after empty result; restaurant cuisine category may differ from dish name.",
                                "original_args": args,
                                "effective_args": relaxed,
                            }
                            restaurants = result.get("restaurants") or []
                        else:
                            if isinstance(relaxed_result, dict):
                                relaxed_result.setdefault("original_args", args)
                                relaxed_result.setdefault("effective_args", relaxed)
                                relaxed_result.setdefault("note", "Retried without cuisine after empty result.")
                                result = relaxed_result
                                restaurants = result.get("restaurants") or []
                if name == "search_restaurants" and isinstance(result, dict) and result.get("ok", True) and len(result.get("restaurants") or []) == 0:
                    empty_searches += 1
                    hint_parts = ["No restaurants matched these filters."]
                    if args.get("cuisine"):
                        hint_parts.append("Cuisine filter was removed/reconsidered; try broader dish search via menus.")
                    if args.get("max_eta") is not None:
                        hint_parts.append("Try omitting max_eta or increasing it.")
                    if args.get("max_price") is not None:
                        hint_parts.append("If budget is not strict, try without max_price then pick an in-budget dish from menu.")
                    hint_parts.append("Keep city and required safety constraints; do not guess unavailable data.")
                    result = {**result, "hint": " ".join(hint_parts), "empty_search_count": empty_searches}
                    if empty_searches >= 3:
                        chat_messages.append(
                            ToolMessage(
                                content=json.dumps(_compact_tool_content_for_llm(name, result), ensure_ascii=False, default=str),
                                name=name,
                                tool_call_id=call_id,
                            )
                        )
                        response_text = (
                            "I couldn't find open restaurants matching those filters right now. "
                            "I can try a broader search (same city and safety constraints) or you can relax a constraint like cuisine, ETA, or price."
                        )
                        _stream_text(response_text, config)
                        return {
                            "messages": [AIMessage(content=response_text)],
                            "response_text": response_text,
                            "tool_trace": tool_trace,
                            "cart_snapshot": cart_snapshot,
                            "pending_preview": pending_preview,
                            "awaiting_confirmation": pending_preview is not None,
                            "llm_calls": llm_calls,
                            "tool_call_count": tool_call_count,
                            "usage": usage,
                        }
            compact_for_llm = _compact_tool_content_for_llm(name, result) if isinstance(result, dict) else result
            chat_messages.append(
                ToolMessage(
                    content=json.dumps(compact_for_llm, ensure_ascii=False, default=str),
                    name=name,
                    tool_call_id=call_id,
                )
            )

    # Deterministic safety net: after cart edits, always show cart and a fresh preview.
    if last_tool_name == "add_to_cart" or (last_tool_name == "view_cart" and not preview_since_edit and not constraints.get("is_cart_view")):
        for name, args in (("view_cart", {}), ("preview_order", {})):
            if name in tools_by_name:
                result = await _execute(name, args, f"det_{name}")
                chat_messages.append(
                    ToolMessage(
                        content=json.dumps(result, ensure_ascii=False, default=str),
                        name=name,
                        tool_call_id=f"det_{name}",
                    )
                )

    if pending_preview is not None:
        response_text = str(pending_preview.get("preview") or "") + (
            "\nPlease confirm explicitly using the preview confirmation; I have not placed the order yet."
        )
    else:
        response_text = (
            "I wasn't able to complete that in the allowed steps. Nothing was ordered; "
            "please try a more specific request."
        )
    _stream_text(response_text, config)
    return {
        "messages": [AIMessage(content=response_text)],
        "response_text": response_text,
        "tool_trace": tool_trace,
        "cart_snapshot": cart_snapshot,
        "pending_preview": pending_preview,
        "awaiting_confirmation": pending_preview is not None,
        "llm_calls": llm_calls,
        "tool_call_count": tool_call_count,
        "usage": usage,
    }


async def confirm_gate(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    """Human-in-the-loop boundary using LangGraph interrupt()."""
    if not state.get("awaiting_confirmation"):
        return {}
    preview = state.get("pending_preview")
    emit = _emitter(config)
    gateway = config.get("configurable", {}).get("gateway")

    if _is_expired(preview):
        try:
            data = await gateway.call_tool("preview_order", {}, allow_place_order=False)
            if data.get("ok", True):
                fresh = _preview_from_result(data)
                _emit_preview_once(fresh, config)
                text = "Your previous confirmation expired; I prepared a fresh preview. Please confirm again."
                _stream_text(text, config)
                return {
                    "pending_preview": fresh,
                    "awaiting_confirmation": True,
                    "confirm_approval": None,
                    "response_text": text,
                }
        except McpToolError as exc:
            err = error_event(exc.code, exc.message)
            emit("error", err)
            _stream_text(exc.message, config)
            return {
                "pending_preview": None,
                "awaiting_confirmation": False,
                "confirm_approval": None,
                "response_text": exc.message,
            }

    review = interrupt(
        {
            "type": "order_confirmation",
            "confirmation_id": preview["confirmation_id"],
            "preview": preview.get("preview"),
            "total_inr": preview.get("total_inr"),
            "requires_high_value_ack": preview.get("requires_high_value_ack"),
            "threshold_inr": preview.get("threshold_inr"),
            "expires_at": preview.get("expires_at"),
        }
    )
    if not isinstance(review, dict):
        review = {"approved": False}
    if review.get("approved") is not True:
        text = "Okay, I didn't place the order."
        _stream_text(text, config)
        return {
            "pending_preview": None,
            "awaiting_confirmation": False,
            "confirm_approval": None,
            "response_text": text,
        }
    if str(review.get("confirmation_id") or "") != str(preview["confirmation_id"]):
        err = error_event("confirmation_mismatch", "Confirmation ID does not match the pending preview")
        emit("error", err)
        _stream_text(err["message"], config)
        return {
            "pending_preview": None,
            "awaiting_confirmation": False,
            "confirm_approval": None,
            "response_text": err["message"],
        }
    if preview.get("requires_high_value_ack") and not review.get("high_value_acknowledged"):
        err = error_event(
            "high_value_ack_required",
            f"Total {preview.get('total_inr')} exceeds {preview.get('threshold_inr')}; explicit high-value acknowledgement is required.",
        )
        emit("error", err)
        text = err["message"] + " Please confirm again with high-value acknowledgement."
        _stream_text(text, config)
        return {
            "awaiting_confirmation": True,
            "confirm_approval": None,
            "response_text": text,
        }
    return {
        "awaiting_confirmation": False,
        "confirm_approval": {
            "approved": True,
            "confirmation_id": str(preview["confirmation_id"]),
            "high_value_acknowledged": bool(review.get("high_value_acknowledged", False)),
        },
    }


def after_confirm_gate(state: GenieState) -> str:
    if state.get("confirm_approval"):
        return "place_order_node"
    if state.get("awaiting_confirmation"):
        return "respond"
    # When tool_agent already streamed its final answer, avoid duplicating tokens.
    if state.get("response_text"):
        return END
    return "respond"


async def place_order_node(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    """Deterministic order placement using only the server-issued confirmation ID."""
    preview = state.get("pending_preview") or {}
    approval = state.get("confirm_approval") or {}
    emit = _emitter(config)
    gateway = config.get("configurable", {}).get("gateway")
    confirmation_id = str(preview.get("confirmation_id") or "")

    if not confirmation_id or str(approval.get("confirmation_id") or "") != confirmation_id:
        err = error_event("confirmation_required", "A matching server-issued confirmation_id is required")
        emit("error", err)
        _stream_text(err["message"], config)
        return {"pending_preview": None, "awaiting_confirmation": False, "confirm_approval": None, "error": err, "response_text": err["message"]}
    if _is_expired(preview):
        err = error_event("confirmation_expired", "Confirmation expired; please preview again")
        emit("error", err)
        _stream_text(err["message"], config)
        return {"pending_preview": None, "awaiting_confirmation": False, "confirm_approval": None, "error": err, "response_text": err["message"]}
    if preview.get("requires_high_value_ack") and not approval.get("high_value_acknowledged"):
        err = error_event("high_value_ack_required", "High-value acknowledgement is required")
        emit("error", err)
        _stream_text(err["message"], config)
        return {"pending_preview": None, "awaiting_confirmation": False, "confirm_approval": None, "error": err, "response_text": err["message"]}

    try:
        data = await gateway.call_tool(
            "place_order",
            {
                "confirmation_id": confirmation_id,
                "high_value_acknowledged": bool(approval.get("high_value_acknowledged", False)),
            },
            allow_place_order=True,
        )
        if data.get("ok") is False:
            err_obj = data.get("error") or {}
            err = error_event(str(err_obj.get("code") or "place_order_failed"), str(err_obj.get("message") or "Order could not be placed"))
            emit("error", err)
            _stream_text(err["message"], config)
            return {"pending_preview": None, "awaiting_confirmation": False, "confirm_approval": None, "error": err, "response_text": err["message"]}
        order = data.get("order") or {}
        emit("order", order_event(order))
        response = (
            f"Order placed! Order {order.get('id', '')} is {order.get('status', 'PLACED')}, "
            f"total Rs. {order.get('total_inr', '0.00')}."
        )
        _stream_text(response, config)
        return {
            "order_result": order,
            "pending_preview": None,
            "awaiting_confirmation": False,
            "confirm_approval": None,
            "response_text": response,
        }
    except McpToolError as exc:
        err = error_event(exc.code, exc.message)
        emit("error", err)
        _stream_text(exc.message, config)
        return {"pending_preview": None, "awaiting_confirmation": False, "confirm_approval": None, "error": err, "response_text": exc.message}


async def respond(state: GenieState, config: RunnableConfig) -> dict[str, Any]:
    question = state.get("clarification_question")
    if question:
        _emitter(config)("clarification", clarification_event(question))
        _stream_text(question, config)
        return {"response_text": question}
    text = state.get("response_text") or "I'm here to help you order from Twiggy."
    _stream_text(text, config)
    return {"response_text": text}


def build_graph() -> Any:
    builder = StateGraph(GenieState)
    builder.add_node("load_profile", load_profile)
    builder.add_node("extract_constraints", extract_constraints)
    builder.add_node("view_cart", view_cart)
    builder.add_node("view_cart_check", view_cart_check)
    builder.add_node("order_action", order_action)
    builder.add_node("tool_agent", tool_agent)
    builder.add_node("confirm_gate", confirm_gate)
    builder.add_node("place_order_node", place_order_node)
    builder.add_node("respond", respond)

    builder.add_edge(START, "load_profile")
    builder.add_edge("load_profile", "extract_constraints")
    builder.add_conditional_edges(
        "extract_constraints",
        route_request,
        {
            "respond": "respond",
            "order_action": "order_action",
            "view_cart_check": "view_cart_check",
            "view_cart": "view_cart",
            "tool_agent": "tool_agent",
        },
    )
    builder.add_conditional_edges(
        "view_cart_check",
        after_view_cart_check,
        {"respond": "respond", "tool_agent": "tool_agent"},
    )
    builder.add_edge("view_cart", "respond")
    builder.add_edge("order_action", END)
    builder.add_edge("tool_agent", "confirm_gate")
    builder.add_conditional_edges(
        "confirm_gate",
        after_confirm_gate,
        {"place_order_node": "place_order_node", "respond": "respond", END: END},
    )
    builder.add_edge("place_order_node", END)
    builder.add_edge("respond", END)
    return builder.compile(checkpointer=InMemorySaver())


graph = build_graph()


def map_stream_chunk(mode: str, data: Any, emitted_tokens: set[int]) -> list[tuple[str, dict[str, Any]]]:
    """Map LangGraph astream chunks to frozen SSE event tuples."""
    out: list[tuple[str, dict[str, Any]]] = []
    if mode == "custom" and isinstance(data, dict) and CUSTOM_EVENT_KEY in data:
        ev = data[CUSTOM_EVENT_KEY]
        if isinstance(ev, dict) and "type" in ev and "payload" in ev:
            out.append((str(ev["type"]), ev["payload"]))
    elif mode == "messages":
        chunk, _meta = data if isinstance(data, tuple) and len(data) == 2 else (data, {})
        content = getattr(chunk, "content", None)
        if isinstance(content, str) and content:
            out.append(("token", token_event(content)))
    elif mode == "updates" and isinstance(data, dict) and "__interrupt__" in data:
        interrupts = data["__interrupt__"]
        for intr in interrupts or []:
            value = getattr(intr, "value", None)
            if isinstance(value, dict) and value.get("type") == "order_confirmation":
                out.append(("preview", preview_event(value)))
    return out


async def stream_turn(
    graph_input: Any,
    *,
    user_id: str,
    conversation_id: str,
    access_token: str,
    event_sink: ListEventSink | None = None,
    llm_mode: str | None = None,
    gateway_factory: Any = None,
    profile_fetcher: Any = None,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """Yield SSE (event_type, payload) pairs for a single chat turn."""
    started = time.perf_counter()
    config = thread_config(user_id, conversation_id)
    config["configurable"].update(
        {
            "access_token": access_token,
            "event_sink": event_sink,
            "llm_mode": llm_mode,
            "gateway_factory": gateway_factory,
            "profile_fetcher": profile_fetcher,
            "emitted_previews": set(),
        }
    )
    model_name = settings.GROQ_MODEL if (llm_mode or settings.llm_mode) == "groq" else "genie-deterministic-stub"
    usage: dict[str, Any] = {}
    tool_call_count = 0
    seen_tool_event_ids: set[tuple[str, str]] = set()
    try:
        async with acquire_gateway(access_token, config) as gateway:
            config["configurable"]["gateway"] = gateway
            async for mode, data in graph.astream(
                graph_input,
                config,
                stream_mode=["messages", "custom", "updates"],
            ):
                for event_type, payload in map_stream_chunk(mode, data, set()):
                    if event_type in {"tool_call", "tool_result"}:
                        dedupe_key = (event_type, str(payload.get("id") or ""))
                        if dedupe_key in seen_tool_event_ids:
                            continue
                        seen_tool_event_ids.add(dedupe_key)
                    if event_type == "tool_call":
                        tool_call_count += 1
                    if event_type == "preview":
                        cid = str(payload.get("confirmation_id") or "")
                        seen = config["configurable"]["emitted_previews"]
                        if cid in seen:
                            continue
                        seen.add(cid)
                    yield event_type, payload
        state = graph.get_state(config)
        values = state.values or {}
        usage = values.get("usage") or usage
    except Exception as exc:
        err = _unwrap_error(exc)
        error_emitted = True
        yield "error", error_event(err["code"], err["message"])
    latency_ms = int((time.perf_counter() - started) * 1000)
    yield "done", {
        "usage": {
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "model": str(usage.get("model") or model_name),
        },
        "tool_call_count": tool_call_count,
        "latency_ms": latency_ms,
    }
