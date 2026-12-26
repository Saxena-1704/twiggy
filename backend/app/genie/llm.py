"""LLM provider selection and the deterministic stub planner.

Groq (`ChatGroq`) is the default when GROQ_API_KEY is configured. When no key is
present, `GENIE_LLM_MODE=auto` selects `DeterministicStubLLM`, a clearly labeled
deterministic planner that drives the *real* MCP tools so end-to-end evaluations
can run honestly without an LLM key. In either mode the LLM is never the
authority for identity, safety, totals, confirmation, or order state.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any, Sequence

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, AnyMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_groq import ChatGroq
from pydantic import Field

from app.core.config import settings
from app.genie.mcp_client import LLM_TOOL_NAMES


def _parse_tool_content(content: Any) -> dict[str, Any]:
    if isinstance(content, dict):
        return content
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
            if isinstance(parsed, dict):
                return parsed
        except (ValueError, TypeError):
            return {}
    return {}


def _last_tool(messages: Sequence[AnyMessage]) -> tuple[str, dict[str, Any]] | None:
    for msg in reversed(messages):
        if isinstance(msg, ToolMessage):
            return str(msg.name or ""), _parse_tool_content(msg.content)
    return None


def _tool_messages(messages: Sequence[AnyMessage]) -> list[tuple[str, dict[str, Any]]]:
    return [
        (str(m.name or ""), _parse_tool_content(m.content))
        for m in messages
        if isinstance(m, ToolMessage)
    ]


def _user_text(messages: Sequence[AnyMessage]) -> str:
    for msg in reversed(messages):
        if getattr(msg, "type", None) == "human":
            return str(msg.content or "")
    return ""


def _tool_call(name: str, args: dict[str, Any]) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": f"stub_{uuid.uuid4().hex[:12]}"}],
    )


class DeterministicStubLLM(BaseChatModel):
    """Deterministic planner: emits real tool_calls and honest final text.

    Explicitly a stub (model name `genie-deterministic-stub`), used only when no
    Groq key is available. It never fabricates IDs; all data comes from tool results.
    """

    constraints: dict[str, Any] = Field(default_factory=dict)
    profile: dict[str, Any] = Field(default_factory=dict)
    cart_snapshot: dict[str, Any] | None = None
    model_name: str = "genie-deterministic-stub"
    allowed_tools: tuple[str, ...] = Field(default_factory=lambda: LLM_TOOL_NAMES)

    @property
    def _llm_type(self) -> str:
        return "genie-deterministic-stub"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> "DeterministicStubLLM":
        allowed = tuple(
            str(getattr(t, "name", ""))
            for t in tools
            if str(getattr(t, "name", "")) in LLM_TOOL_NAMES
        )
        return self.model_copy(update={"allowed_tools": allowed or ("view_cart",)})

    def _can(self, name: str) -> bool:
        return name in self.allowed_tools and name in LLM_TOOL_NAMES

    def _search_args(self) -> dict[str, Any]:
        c = self.constraints
        args: dict[str, Any] = {"open_only": True}
        if c.get("city"):
            args["city"] = c["city"]
        if c.get("cuisine"):
            args["cuisine"] = c["cuisine"]
        if c.get("diet") in {"veg", "jain"}:
            args["veg_only"] = True
        if c.get("max_price") is not None:
            args["max_price"] = float(c["max_price"])
        if c.get("max_eta") is not None:
            args["max_eta"] = int(c["max_eta"])
        return args

    @staticmethod
    def _restaurants(messages: Sequence[AnyMessage]) -> list[dict[str, Any]]:
        for name, data in reversed(_tool_messages(messages)):
            if name == "search_restaurants" and data.get("ok", True):
                return list(data.get("restaurants") or [])
        return []

    @staticmethod
    def _cart(messages: Sequence[AnyMessage]) -> dict[str, Any] | None:
        for name, data in reversed(_tool_messages(messages)):
            if name in {"view_cart", "add_to_cart"} and data.get("ok", True):
                cart = data.get("cart")
                if isinstance(cart, dict):
                    return cart
        return None

    def _choose_restaurant(
        self, restaurants: list[dict[str, Any]], consumed_ids: set[str]
    ) -> dict[str, Any] | None:
        candidates = [
            r
            for r in restaurants
            if str(r.get("id")) not in consumed_ids
            and (r.get("is_open", True) and r.get("is_currently_open", True))
        ]
        if not candidates:
            candidates = [
                r
                for r in restaurants
                if str(r.get("id")) not in consumed_ids and r.get("is_open", True)
            ]
        query = (self.constraints.get("restaurant_query") or "").lower()
        if query:
            for r in candidates:
                if query in str(r.get("name") or "").lower():
                    return r
            return None
        if self.constraints.get("safe_dish_count") is not None:
            pass
        return candidates[0] if candidates else None

    @staticmethod
    def _dish_score(dish: dict[str, Any], c: dict[str, Any]) -> float:
        if not dish.get("allowed_for_user", False):
            return float("-inf")
        if dish.get("violations"):
            return float("-inf")
        diet = c.get("diet")
        if diet == "veg" and dish.get("veg_type") != "veg":
            return float("-inf")
        if diet == "jain" and not dish.get("jain_friendly", False):
            return float("-inf")
        allergens = {str(a).lower().replace(" ", "_") for a in (dish.get("allergens") or [])}
        user_allergens = set(c.get("allergens") or [])
        if allergens & user_allergens:
            return float("-inf")
        price = float(dish.get("price_inr") or 0.0)
        max_price = c.get("max_price")
        if max_price is not None and price > float(max_price):
            return float("-inf")
        eta = dish.get("eta")
        eta_min = None
        if isinstance(eta, dict):
            eta_min = eta.get("eta_minutes")
        elif eta is not None:
            eta_min = eta
        max_eta = c.get("max_eta")
        if max_eta is not None and eta_min is not None and int(eta_min) > int(max_eta):
            return float("-inf")

        score = -price / 100.0
        if user_allergens and not dish.get("allergens_complete", False):
            score -= 5.0  # conservative: prefer complete allergen data
        if c.get("spice_level") is not None:
            spice = int(dish.get("spice_level") or 0)
            score -= max(0, int(c["spice_level"]) - spice) * 3.0
        name_low = str(dish.get("name") or "").lower()
        tokens = [str(t).lower() for t in (c.get("dish_tokens") or [])]
        if tokens:
            score += 12.0 * sum(1 for t in tokens if t in name_low)
        return score

    def _choose_dish(self, dishes: list[dict[str, Any]]) -> dict[str, Any] | None:
        scored = [
            (self._dish_score(d, self.constraints), d)
            for d in dishes
        ]
        scored = [(s, d) for s, d in scored if s != float("-inf")]
        if not scored:
            return None
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return scored[0][1]

    @staticmethod
    def _extract_order_id(text: str) -> str | None:
        m = re.search(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
            text,
            re.IGNORECASE,
        )
        return m.group(0) if m else None

    def _decide(self, messages: Sequence[AnyMessage]) -> AIMessage:
        c = self.constraints
        text = _user_text(messages)
        last = _last_tool(messages)
        trace = _tool_messages(messages)
        tool_names = [n for n, _ in trace]

        if last is None:
            if c.get("order_action") in {"track", "cancel"}:
                order_id = self._extract_order_id(text)
                if not order_id:
                    return AIMessage(
                        content="Please share the order ID you want to "
                        + ("cancel." if c["order_action"] == "cancel" else "track.")
                    )
                tool = "cancel_order" if c["order_action"] == "cancel" else "track_order"
                if self._can(tool):
                    return _tool_call(tool, {"order_id": order_id})
            if c.get("is_cart_view") and self._can("view_cart"):
                return _tool_call("view_cart", {})
            if c.get("is_quantity_edit"):
                items = (self.cart_snapshot or {}).get("items") or []
                if not items:
                    return AIMessage(
                        content="Your cart is empty, so there's nothing to change yet. "
                        "Tell me which dish you'd like and I'll add it."
                    )
                if self._can("view_cart"):
                    return _tool_call("view_cart", {})
            if self._can("search_restaurants"):
                return _tool_call("search_restaurants", self._search_args())
            return AIMessage(content="I'm unable to access the ordering tools right now.")

        name, data = last
        if data.get("ok") is False:
            err = data.get("error") or {}
            return AIMessage(
                content=f"I couldn't complete that step: {err.get('message') or 'the tool failed'}. "
                "Nothing was ordered."
            )

        if name == "search_restaurants":
            restaurants = list(data.get("restaurants") or [])
            consumed = {
                d.get("restaurant_id") or d.get("id")
                for n, payload in trace
                if n == "get_menu"
                for d in (payload.get("dishes") or [])
            }
            chosen = self._choose_restaurant(restaurants, set(str(x) for x in consumed if x))
            if chosen is None:
                if c.get("restaurant_query"):
                    return AIMessage(
                        content=f"I couldn't find '{c['restaurant_query']}' among open restaurants "
                        "matching your constraints. Nothing was ordered."
                    )
                return AIMessage(
                    content="No open restaurants matched your constraints, so I didn't add anything to your cart."
                )
            if self._can("get_menu"):
                return _tool_call("get_menu", {"restaurant_id": str(chosen["id"])})
            return AIMessage(content="I can't retrieve menus right now.")

        if name == "get_menu":
            restaurants = self._restaurants(messages)
            consumed_ids = {
                str((payload.get("restaurant") or {}).get("id"))
                for n, payload in trace
                if n == "get_menu"
            }
            dish = self._choose_dish(list(data.get("dishes") or []))
            if dish is not None and self._can("add_to_cart"):
                qty = int(c.get("quantity") or 1)
                return _tool_call(
                    "add_to_cart", {"dish_id": str(dish["id"]), "quantity": qty}
                )
            next_restaurant = self._choose_restaurant(restaurants, consumed_ids)
            if next_restaurant is not None and self._can("get_menu"):
                return _tool_call(
                    "get_menu", {"restaurant_id": str(next_restaurant["id"])}
                )
            if c.get("dish_tokens") and len(c["dish_tokens"]) >= 2:
                return AIMessage(
                    content="I couldn't find that dish in a safe form that satisfies your diet, "
                    "allergens, and budget. I didn't add anything to your cart; tell me if you'd "
                    "like me to suggest a different safe dish."
                )
            return AIMessage(
                content="I couldn't find a dish that satisfies your dietary restrictions and "
                "budget, so I didn't add anything to your cart."
            )

        if name == "add_to_cart":
            if self._can("view_cart"):
                return _tool_call("view_cart", {})
            return AIMessage(content="Your cart was updated, but I couldn't display it.")

        if name == "view_cart":
            cart = data.get("cart") or {}
            items = list(cart.get("items") or [])
            if c.get("is_cart_view") and "add_to_cart" not in tool_names:
                return AIMessage(
                    content=f"Your cart has {len(items)} item(s), total Rs. {cart.get('total_inr', '0.00')}."
                )
            if (
                c.get("is_quantity_edit")
                and "add_to_cart" not in tool_names
                and items
                and self._can("add_to_cart")
            ):
                qty = int(c.get("quantity") or 1)
                return _tool_call(
                    "add_to_cart",
                    {"dish_id": str(items[0]["dish_id"]), "quantity": qty},
                )
            if self._can("preview_order"):
                return _tool_call("preview_order", {})
            return AIMessage(content="I couldn't generate an order preview.")

        if name == "preview_order":
            return AIMessage(
                content=str(
                    data.get("preview")
                    or f"Your order total is Rs. {data.get('total_inr', '0.00')}. "
                    "Please confirm to proceed."
                )
                + "\nPlease confirm explicitly using the preview confirmation; I have not placed the order yet."
            )

        if name in {"track_order", "cancel_order"}:
            order = data.get("order") or {}
            verb = "cancelled" if name == "cancel_order" else "currently"
            return AIMessage(
                content=f"Order {order.get('id', '')} is {verb} {order.get('status', 'unknown')}, "
                f"total Rs. {order.get('total_inr', '0.00')}."
            )

        return AIMessage(content="I couldn't complete your request; nothing was ordered.")

    def _generate(
        self,
        messages: list[AnyMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._decide(messages))])

    async def _astream(
        self,
        messages: list[AnyMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ):
        message = self._decide(messages)
        if message.tool_calls:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": tc["name"],
                            "args": json.dumps(tc["args"]),
                            "id": tc.get("id"),
                            "index": idx,
                        }
                        for idx, tc in enumerate(message.tool_calls)
                    ],
                )
            )
            return
        text = str(message.content or "")
        for piece in re.findall(r"\S+\s*", text):
            yield ChatGenerationChunk(message=AIMessageChunk(content=piece))


def get_chat_model(
    *,
    mode: str | None = None,
    constraints: dict[str, Any] | None = None,
    profile: dict[str, Any] | None = None,
    cart_snapshot: dict[str, Any] | None = None,
) -> BaseChatModel:
    """Return a ChatGroq model or the deterministic stub planner."""
    selected = mode or settings.llm_mode
    if selected == "groq":
        if not settings.GROQ_API_KEY:
            raise ValueError("GROQ_API_KEY is required when GENIE_LLM_MODE=groq")
        return ChatGroq(
            model=settings.GROQ_MODEL,
            api_key=settings.GROQ_API_KEY,
            temperature=0,
        )
    if selected == "stub":
        return DeterministicStubLLM(
            constraints=constraints or {},
            profile=profile or {},
            cart_snapshot=cart_snapshot,
        )
    raise ValueError(f"Unsupported LLM mode: {selected}")
