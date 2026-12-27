"""One user message: guarded tool access and everything that has to be remembered afterwards."""

import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

from ..catalog import get_catalog
from .constraints import Constraints
from .context import TurnContext
from .mcp_client import ToolResult, TwiggyTools

Emit = Callable[[dict[str, Any]], Awaitable[None]]

ASK_MODE_TOOLS = {"search_restaurants", "get_menu", "view_cart", "track_order"}


class Turn:
    def __init__(self, text: str, ctx: TurnContext, stated: Constraints, ask: bool, tools: TwiggyTools, emit: Emit):
        self.text = text
        self.ctx = ctx
        self.stated = stated  # limits in this very message
        self.ask = ask
        self.tools = tools
        self.emit = emit
        self.cart = ctx.cart.model_dump(mode="json")
        self.preview: dict[str, Any] | None = None
        self.options: list[dict] = ctx.last_options
        self.cart_changed = False
        self.tool_calls = 0
        self.input_tokens = self.output_tokens = 0
        self.model = "rules"
        self.reply = ""

    async def say(self, text: str) -> None:
        self.reply += text
        await self.emit({"type": "token", "text": text})

    async def call(self, name: str, args: dict[str, Any]) -> ToolResult:
        """Call a tool for the model. Guards run first, so a refused call never reaches the server."""
        if name == "search_restaurants":
            args = self.ctx.constraints.restrict_search(args)
        refusal = self._refusal(name, args)
        return await self._execute(name, args, refusal)

    async def confirmed_order(self, confirmation_id: str) -> ToolResult:
        """place_order is reachable only from here, after the user's own yes. The model is never offered it."""
        return await self._execute("place_order", {"confirmation_id": confirmation_id}, None)

    def _refusal(self, name: str, args: dict[str, Any]) -> ToolResult | None:
        def refuse(code: str, message: str) -> ToolResult:
            return ToolResult(False, {"error": {"code": code, "message": message, "details": {}}})

        if name == "place_order":
            return refuse("USER_MUST_CONFIRM", "Only the user can place the order, by saying yes to the summary.")
        if self.ask and name not in ASK_MODE_TOOLS:
            return refuse("ASK_FIRST", "Ask the user what they want before changing the cart.")
        if name == "cancel_order" and not (
            re.search(r"cancel|radd|nahi chahiye", self.text, re.I) or self.ctx.asked_question
        ):
            return refuse("USER_MUST_ASK", "Cancel only when the user asks for it.")
        if name == "add_to_cart" and args.get("quantity", 1):
            return self._limit_problem(args, refuse)
        return None

    def _limit_problem(self, args: dict[str, Any], refuse) -> ToolResult | None:
        dish = get_catalog().dishes.get(str(args.get("dish_id", "")).strip().upper())
        if not dish:
            return None
        if problem := self.ctx.constraints.dish_problem(dish):
            return refuse("BREAKS_USER_REQUEST", f"The user ruled this out. {problem}. Choose another dish.")
        if self.stated.max_total:
            quantity = int(args.get("quantity", 1))
            same = [] if args.get("replace_cart") else self.cart["items"]
            in_cart = next((i["quantity"] for i in same if i["dish_id"] == dish.id), 0)
            others = sum(i["line_total"] for i in same if i["dish_id"] != dish.id)
            total = others + dish.price * (quantity if args.get("mode") == "set" else in_cart + quantity)
            if total > self.stated.max_total:
                return refuse(
                    "OVER_STATED_LIMIT",
                    f"The total would be ₹{total}, but the user said at most ₹{self.stated.max_total}.",
                )
        return None

    async def _execute(self, name: str, args: dict[str, Any], refusal: ToolResult | None) -> ToolResult:
        self.tool_calls += 1
        call_id = self.tool_calls
        await self.emit({"type": "tool_start", "id": call_id, "name": name, "args": args})
        started = time.perf_counter()
        result = refusal or await self.tools.call(name, args)
        await self.emit(
            {
                "type": "tool_end",
                "id": call_id,
                "name": name,
                "ok": result.ok,
                "summary": summarise(name, result),
                "ms": round((time.perf_counter() - started) * 1000),
            }
        )
        if result.ok:
            await self._remember(name, result.data)
        return result

    async def _remember(self, name: str, data: dict[str, Any]) -> None:
        if name == "search_restaurants":
            self.options = [
                {
                    "id": d["id"],
                    "name": d["name"],
                    "price": d["price"],
                    "spice": d["spice_level"],
                    "restaurant": r["name"],
                }
                for r in data["restaurants"]
                for d in r["dishes"][:2]
            ][:6]
        elif name in ("add_to_cart", "view_cart"):
            if name == "add_to_cart":
                self.cart_changed, self.preview = True, None
            self.cart = data
            await self.emit({"type": "cart", "cart": data})
        elif name == "preview_order":
            self.preview, self.cart_changed = data, False
            await self.emit({"type": "preview", "preview": data})
        elif name in ("place_order", "track_order", "cancel_order"):
            await self.emit({"type": "order", "order": data})


def summarise(name: str, result: ToolResult) -> str:
    """One readable line for the tool trace."""
    if not result.ok:
        return result.error.get("message", "Failed")
    d = result.data
    match name:
        case "search_restaurants":
            if not d["total_dishes"]:
                return "Nothing fits"
            found = f"{d['total_dishes']} safe dishes, showing {len(d['restaurants'])} restaurants"
            return found if d["match"] == "exact" else f"No exact match. {found}"
        case "get_menu":
            safe = sum(x["orderable"] for x in d["dishes"])
            return f"{d['restaurant']['name']}: {safe} of {len(d['dishes'])} dishes are safe to order"
        case "add_to_cart" | "view_cart":
            return f"{d['item_count']} item(s), ₹{d['total']}" if d["items"] else "The cart is empty"
        case "preview_order":
            return f"₹{d['cart']['total']}, about {d['cart']['eta_minutes']} min. Waiting for a yes"
        case _:
            return f"Order {d['status'].replace('_', ' ').lower()}, ₹{d['total']}"


def compact(name: str, result: ToolResult) -> dict[str, Any]:
    """The part of a tool result the model needs. Keeps prompts small on the free tier."""
    if not result.ok:
        return result.data
    d = result.data
    keep = ("id", "name", "price", "veg_type", "spice_level", "rating", "eta_minutes", "allergens")
    if name == "search_restaurants":
        return {
            "match": d["match"],
            "notices": d["notices"],
            "restaurants": [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "cuisine": r["cuisine"],
                    "dishes": [{k: x[k] for k in keep} for x in r["dishes"]],
                }
                for r in d["restaurants"]
            ],
        }
    if name == "get_menu":
        return {
            "restaurant": d["restaurant"]["name"],
            "is_open": d["restaurant"]["is_open"],
            "notices": d["notices"],
            "dishes": [{k: x[k] for k in keep} for x in d["dishes"] if x["orderable"]],
            "hidden_unsafe_dishes": sum(not x["orderable"] for x in d["dishes"]),
        }
    if name == "preview_order":
        return {
            "total": d["cart"]["total"],
            "eta_minutes": d["cart"]["eta_minutes"],
            "needs_second_confirmation": d["needs_second_confirmation"],
            "status": "waiting for the user's yes",
        }
    return d
