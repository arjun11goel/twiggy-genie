"""The agent loop: consent, ask-or-act, model and tools, then a preview."""

import asyncio
import json
import logging
import time
from collections import defaultdict
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from ..catalog import get_catalog
from ..db import SessionLocal
from ..models import ChatMessage, ChatState
from . import llm, rules_planner
from .constraints import Constraints, parse_constraints
from .context import TurnContext, load_context, system_prompt
from .mcp_client import TwiggyTools, twiggy_tools
from .policy import classify_reply, should_ask
from .turn import ASK_MODE_TOOLS, Turn, compact

log = logging.getLogger("twiggy.genie")

MAX_STEPS = 8
HISTORY_MESSAGES = 10
CONFIRM_QUESTION = "Shall I place this order? Reply yes to confirm."

_user_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


async def chat(user_id: str, token: str, text: str) -> AsyncIterator[dict[str, Any]]:
    """Handle one message and yield events for the browser."""
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    task = asyncio.create_task(_run(user_id, token, text, queue))
    while (event := await queue.get()) is not None:
        yield event
    await task


async def _run(user_id: str, token: str, text: str, queue: asyncio.Queue) -> None:
    started = time.perf_counter()
    recorded: list[dict[str, Any]] = []

    async def emit(event: dict[str, Any]) -> None:
        if event["type"] in ("tool_start", "tool_end", "preview", "order"):
            recorded.append(event)
        await queue.put(event)

    try:
        async with _user_locks[user_id]:
            ctx = await run_in_threadpool(_load, user_id)
            async with twiggy_tools(token) as tools:
                turn = await _handle(text, ctx, tools, emit)
            await run_in_threadpool(_save, user_id, text, turn, recorded)
            await emit(
                {
                    "type": "done",
                    "stats": {
                        "model": turn.model,
                        "tool_calls": turn.tool_calls,
                        "input_tokens": turn.input_tokens,
                        "output_tokens": turn.output_tokens,
                        "latency_ms": round((time.perf_counter() - started) * 1000),
                    },
                }
            )
    except Exception:
        log.exception("Chat turn failed")
        await emit({"type": "error", "message": "Something went wrong and nothing was ordered. Please try again."})
    finally:
        await queue.put(None)


async def _handle(text: str, ctx: TurnContext, tools: TwiggyTools, emit) -> Turn:
    stated = parse_constraints(text)
    ctx.constraints = ctx.constraints.merged_with(stated)
    ask = should_ask(
        text,
        get_catalog(),
        stated,
        cart_has_items=bool(ctx.cart.items),
        answering_question=ctx.asked_question,
        has_options=bool(ctx.last_options),
    )
    turn = Turn(text, ctx, stated, ask, tools, emit)

    if ctx.pending_confirmation:
        reply = classify_reply(text)
        if reply == "yes":
            await _place(turn, ctx.pending_confirmation)
            return turn
        if reply == "no":
            await turn.say("Okay, I have not ordered anything. Your cart is saved. What would you like to change?")
            return turn

    try:
        await _model_loop(turn)
    except llm.LLMUnavailable as error:
        log.warning("Using the rules planner: %s", error)
        if turn.reply:
            await turn.say("\n")
        if turn.tool_calls == 0:
            turn.model = "rules"
            await rules_planner.run(turn)
        elif not turn.cart_changed and not turn.preview:
            await turn.say("I could not finish that. Please send it again in a moment.")

    if turn.ask and "?" not in turn.reply:
        await turn.say(" What would you like to eat?")
    # A changed cart is always followed by a fresh preview, whether or not the model remembered to ask for one.
    if turn.cart_changed and turn.cart["items"]:
        await turn.call("preview_order", {})
    if turn.preview:
        await turn.say(_confirm_text(turn))
    elif not turn.reply.strip():
        await turn.say("I could not find an answer to that. Could you say it another way?")
    return turn


def _confirm_text(turn: Turn) -> str:
    warning = ""
    if turn.preview["needs_second_confirmation"]:
        warning = (
            f"Note: ₹{turn.preview['cart']['total']} is "
            f"{' and '.join(turn.preview['confirmation_reasons']).replace('Rs ', '₹')}. "
        )
    return f"{'\n\n' if turn.reply.strip() else ''}{warning}{CONFIRM_QUESTION}"


async def _place(turn: Turn, confirmation_id: str) -> None:
    result = await turn.confirmed_order(confirmation_id)
    if result.ok:
        order = result.data
        turn.ctx.constraints = Constraints()
        turn.options = []
        turn.cart = {
            **turn.cart,
            "items": [],
            "item_count": 0,
            "total": 0,
            "restaurant_name": None,
            "restaurant_id": None,
        }
        await turn.emit({"type": "cart", "cart": turn.cart})
        await turn.say(
            f"Order placed with {order['restaurant_name']}. Total ₹{order['total']}, arriving in about "
            f"{order['eta_minutes']} minutes. I will post updates here."
        )
        return
    error = result.error
    if error["code"] == "SECOND_CONFIRMATION_REQUIRED":
        turn.preview = {"confirmation_id": error["details"]["confirmation_id"]}
        reasons = " and ".join(error["details"]["reasons"]).replace("Rs ", "₹")
        await turn.say(
            f"Checking once more, because ₹{error['details']['total']} is {reasons}. Nothing is ordered yet. Reply yes again to place it."
        )
        return
    if error["code"] in ("CART_CHANGED", "CONFIRMATION_EXPIRED", "CONFIRMATION_USED", "CONFIRMATION_INVALID"):
        retry = await turn.call("preview_order", {})
        if retry.ok:
            await turn.say(f"The earlier summary is out of date, so here is a new one. {CONFIRM_QUESTION}")
            return
        error = retry.error
    await turn.say(f"I could not place the order. {error['message']}")


async def _model_loop(turn: Turn) -> None:
    if not llm.model_chain():
        raise llm.LLMUnavailable("No API key is configured")
    specs = [s for s in await turn.tools.specs() if s["function"]["name"] != "place_order"]
    if turn.ask:
        specs = [s for s in specs if s["function"]["name"] in ASK_MODE_TOOLS]
    messages = [
        {"role": "system", "content": system_prompt(turn.ctx, turn.ask)},
        *turn.ctx.history,
        {"role": "user", "content": turn.text},
    ]
    for step in range(MAX_STEPS):
        completion, first_piece = None, True
        async for piece in llm.complete(messages, specs if step < MAX_STEPS - 1 else []):
            if isinstance(piece, llm.Completion):
                completion = piece
                continue
            if first_piece and turn.reply and not turn.reply.endswith("\n"):
                await turn.say("\n")
            first_piece = False
            await turn.say(piece)
        turn.model = completion.model
        turn.input_tokens += completion.input_tokens
        turn.output_tokens += completion.output_tokens
        if not completion.tool_calls:
            return
        messages.append({"role": "assistant", "content": completion.text or None, "tool_calls": completion.tool_calls})
        for call in completion.tool_calls:
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"]["arguments"] or "{}")
                result = await turn.call(name, args if isinstance(args, dict) else {})
                content = compact(name, result)
            except ValueError:
                content = {"error": {"code": "INVALID_ARGUMENTS", "message": "The arguments were not valid JSON"}}
            messages.append(
                {"role": "tool", "tool_call_id": call["id"], "content": json.dumps(content, ensure_ascii=False)}
            )


def _load(user_id: str) -> TurnContext:
    with SessionLocal() as db:
        ctx = load_context(db, user_id)
        rows = db.scalars(
            select(ChatMessage)
            .where(ChatMessage.user_id == user_id)
            .order_by(ChatMessage.id.desc())
            .limit(HISTORY_MESSAGES)
        ).all()
        ctx.history = [{"role": m.role, "content": m.content} for m in reversed(rows)]
        return ctx


def _save(user_id: str, text: str, turn: Turn, events: list[dict[str, Any]]) -> None:
    with SessionLocal() as db:
        state = db.get(ChatState, user_id) or ChatState(user_id=user_id)
        # A yes only counts if it directly answers a summary, so any other turn clears the pending id.
        state.pending_confirmation = turn.preview["confirmation_id"] if turn.preview else None
        state.asked_question = not turn.preview and "?" in turn.reply
        state.constraints = turn.ctx.constraints.to_dict()
        state.last_options = turn.options
        db.add(state)
        db.add_all(
            [
                ChatMessage(user_id=user_id, role="user", content=text),
                ChatMessage(user_id=user_id, role="assistant", content=turn.reply.strip(), events=events),
            ]
        )
        db.commit()
