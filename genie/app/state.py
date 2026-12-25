"""Genie LangGraph state definition."""

from __future__ import annotations

from typing import Any, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from typing_extensions import Annotated


class GenieState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    user_id: str
    conversation_id: str
    profile: dict[str, Any]
    constraints: dict[str, Any]
    tool_trace: list[dict[str, Any]]
    cart_snapshot: dict[str, Any] | None
    pending_preview: dict[str, Any] | None
    awaiting_confirmation: bool
    confirm_approval: dict[str, Any] | None
    high_value_acknowledged: bool
    order_result: dict[str, Any] | None
    clarification_question: str | None
    response_text: str
    error: dict[str, Any] | None
    usage: dict[str, Any]
    turn_count: int
    llm_calls: int
    tool_call_count: int
