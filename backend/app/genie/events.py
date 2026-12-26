"""SSE event formatting and structured event emission.

The wire event names and payload shapes are a frozen cross-service contract.
Nodes emit events through `emit_event`, which writes to the LangGraph
StreamWriter when streaming and/or to an injected EventSink for tests.
"""

from __future__ import annotations

import json
from typing import Any, Protocol

CUSTOM_EVENT_KEY = "__genie_event__"


class EventSink(Protocol):
    def emit(self, event_type: str, payload: dict[str, Any]) -> None: ...


class ListEventSink:
    """Simple in-memory sink used by tests and non-streaming graph invocations."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def emit(self, event_type: str, payload: dict[str, Any]) -> None:
        self.events.append({"type": event_type, "payload": payload})

    def of_type(self, event_type: str) -> list[dict[str, Any]]:
        return [e["payload"] for e in self.events if e["type"] == event_type]


class StreamWriterLike(Protocol):
    def __call__(self, data: Any) -> None: ...


def emit_event(
    event_type: str,
    payload: dict[str, Any],
    *,
    config: dict[str, Any] | None = None,
    writer: StreamWriterLike | None = None,
) -> None:
    """Emit a structured custom event to a StreamWriter and/or EventSink."""
    envelope = {CUSTOM_EVENT_KEY: {"type": event_type, "payload": payload}}
    if writer is not None:
        writer(envelope)
    configurable = (config or {}).get("configurable", {})
    sink = configurable.get("event_sink")
    if sink is not None:
        sink.emit(event_type, payload)


def sse_frame(event_type: str, payload: dict[str, Any]) -> str:
    body = json.dumps(payload, ensure_ascii=False, default=str)
    return f"event: {event_type}\ndata: {body}\n\n"


def token_event(delta: str) -> dict[str, Any]:
    return {"delta": delta}


def tool_call_event(call_id: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {"id": call_id, "name": name, "arguments": arguments}


def tool_result_event(
    call_id: str,
    name: str,
    ok: bool,
    error: dict[str, Any] | None,
    summary: dict[str, Any],
    duration_ms: int,
) -> dict[str, Any]:
    return {
        "id": call_id,
        "name": name,
        "ok": ok,
        "error": error,
        "summary": summary,
        "duration_ms": duration_ms,
    }


def cart_event(cart: dict[str, Any]) -> dict[str, Any]:
    return {"cart": cart}


def preview_event(preview: dict[str, Any]) -> dict[str, Any]:
    return {
        "confirmation_id": str(preview["confirmation_id"]),
        "preview": str(preview.get("preview") or ""),
        "total_inr": str(preview.get("total_inr") or "0.00"),
        "requires_high_value_ack": bool(preview.get("requires_high_value_ack", False)),
        "threshold_inr": str(preview.get("threshold_inr") or "2000.00"),
        "expires_at": str(preview.get("expires_at") or ""),
        "items": list(preview.get("items") or []),
    }


def clarification_event(question: str) -> dict[str, Any]:
    return {"question": question}


def order_event(order: dict[str, Any]) -> dict[str, Any]:
    return {"order": order}


def error_event(code: str, message: str) -> dict[str, Any]:
    return {"code": code, "message": message}


def done_event(
    usage: dict[str, Any], tool_call_count: int, latency_ms: int
) -> dict[str, Any]:
    return {
        "usage": {
            "prompt_tokens": int(usage.get("prompt_tokens", 0)),
            "completion_tokens": int(usage.get("completion_tokens", 0)),
            "model": str(usage.get("model", "")),
        },
        "tool_call_count": int(tool_call_count),
        "latency_ms": int(latency_ms),
    }
