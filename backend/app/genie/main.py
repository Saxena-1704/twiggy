"""Genie agent HTTP/SSE service.

POST /api/chat is the frozen cross-service contract used by the web frontend
and evaluation runner. All commerce operations go through the same MCP tools
exposed to external assistants.
"""

from __future__ import annotations

import time
import uuid
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from langchain_core.messages import HumanMessage
from langgraph.types import Command
from pydantic import BaseModel, Field

from app.core.config import settings
from app.genie.auth import AuthError, user_id_from_authorization
from app.genie.events import ListEventSink, done_event, error_event, sse_frame
from app.genie.graph import graph, stream_turn, thread_config

router = APIRouter(tags=["genie"])


class AuthContext(BaseModel):
    user_id: str
    token: str


def auth_context(authorization: str | None = Header(default=None)) -> AuthContext:
    try:
        user_id = user_id_from_authorization(authorization)
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": exc.code, "message": exc.message},
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    return AuthContext(user_id=user_id, token=authorization.split(" ", 1)[1].strip())


class ConfirmationPayload(BaseModel):
    confirmation_id: str | None = None
    approved: bool = False
    high_value_acknowledged: bool = False


class ChatRequest(BaseModel):
    conversation_id: uuid.UUID
    message: str = Field(default="", max_length=4000)
    confirmation: ConfirmationPayload | None = None


def _sse(error: dict[str, Any], started: float) -> str:
    return sse_frame("error", error) + sse_frame(
        "done", done_event({}, 0, int((time.perf_counter() - started) * 1000))
    )


def _checkpoint_owner_ok(auth: AuthContext, conversation_id: uuid.UUID) -> bool:
    snapshot = graph.get_state(thread_config(auth.user_id, str(conversation_id)))
    values = snapshot.values or {}
    owner = values.get("user_id")
    if owner and str(owner) != str(auth.user_id):
        return False
    return True


@router.post("/api/chat")
async def chat(
    body: ChatRequest, request: Request, auth: AuthContext = Depends(auth_context)
) -> StreamingResponse:
    """Stream SSE frames for one conversational turn or one confirmation resume."""
    if not _checkpoint_owner_ok(auth, body.conversation_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "forbidden", "message": "Conversation belongs to another user"},
        )

    async def event_stream() -> AsyncIterator[str]:
        started = time.perf_counter()
        config = thread_config(auth.user_id, str(body.conversation_id))
        snapshot = graph.get_state(config)
        values = snapshot.values or {}
        pending = values.get("pending_preview")
        awaiting = bool(values.get("awaiting_confirmation")) and pending is not None
        gateway_factory = getattr(request.app.state, "gateway_factory", None)
        profile_fetcher = getattr(request.app.state, "profile_fetcher", None)

        try:
            if body.confirmation is not None:
                if not awaiting:
                    yield _sse(
                        error_event("confirmation_not_pending", "There is no pending order preview to confirm"),
                        started,
                    )
                    return
                if body.confirmation.approved is not True:
                    yield sse_frame("error", error_event("confirmation_declined", "Order was not placed")) + sse_frame(
                        "done", done_event({}, 0, int((time.perf_counter() - started) * 1000))
                    )
                    return
                if str(body.confirmation.confirmation_id) != str(pending["confirmation_id"]):
                    yield _sse(
                        error_event("confirmation_mismatch", "Confirmation ID does not match the pending preview"),
                        started,
                    )
                    return
                if pending.get("requires_high_value_ack") and not body.confirmation.high_value_acknowledged:
                    yield _sse(
                        error_event(
                            "high_value_ack_required",
                            "Order total exceeds Rs. 2000.00; explicit high-value acknowledgement is required",
                        ),
                        started,
                    )
                    return
                graph_input: Any = Command(
                    resume={
                        "approved": True,
                        "confirmation_id": str(pending["confirmation_id"]),
                        "high_value_acknowledged": bool(body.confirmation.high_value_acknowledged),
                    }
                )
            else:
                text = body.message.strip().lower()
                if awaiting and text in {
                    "yes", "y", "confirm", "confirmed", "place the order", "place order",
                    "go ahead", "ok", "okay", "proceed",
                }:
                    yield _sse(
                        error_event(
                            "confirmation_required",
                            "Plain text confirmation cannot place an order. Use the preview confirmation control with the server-issued confirmation ID.",
                        ),
                        started,
                    )
                    return
                graph_input = {
                    "messages": [HumanMessage(content=body.message)],
                    "user_id": auth.user_id,
                    "conversation_id": str(body.conversation_id),
                }

            sink = ListEventSink()
            async for event_type, payload in stream_turn(
                graph_input,
                user_id=auth.user_id,
                conversation_id=str(body.conversation_id),
                access_token=auth.token,
                event_sink=sink,
                gateway_factory=gateway_factory,
                profile_fetcher=profile_fetcher,
            ):
                yield sse_frame(event_type, payload)
        except Exception as exc:  # pragma: no cover - safety net
            yield _sse(error_event("internal_error", f"Unexpected agent error: {exc}"), started)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "X-Accel-Buffering": "no",
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )


def create_standalone_app() -> FastAPI:
    standalone = FastAPI(title="Twiggy Genie Agent", version="0.1.0")
    standalone.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )
    standalone.include_router(router)

    @standalone.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "twiggy-genie-agent"}

    return standalone


app = create_standalone_app()
