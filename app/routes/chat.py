import json
from typing import Annotated, Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, StringConstraints
from sqlalchemy import delete, select

from ..agent.context import meal_suggestion
from ..agent.genie import chat
from ..commerce import Commerce
from ..models import ChatMessage, ChatState
from ..security import CurrentUser, Db, RateLimiter, request_token

router = APIRouter(prefix="/api")

_chat_limit = RateLimiter(limit=20, window_seconds=60)


class ChatIn(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class ChatMessageOut(BaseModel):
    role: str
    content: str
    events: list[dict[str, Any]]


class SuggestionsOut(BaseModel):
    meal: str
    prompts: list[str]


@router.post("/chat")
async def send_message(data: ChatIn, request: Request, user: CurrentUser) -> StreamingResponse:
    """Send a message to Genie. The reply is a stream of server-sent events."""
    _chat_limit.check(user.id)

    async def stream():
        async for event in chat(user.id, request_token(request), data.message):
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@router.get("/chat/history")
def history(user: CurrentUser, db: Db) -> list[ChatMessageOut]:
    rows = db.scalars(
        select(ChatMessage).where(ChatMessage.user_id == user.id).order_by(ChatMessage.id.desc()).limit(40)
    ).all()
    return [ChatMessageOut(role=m.role, content=m.content, events=m.events) for m in reversed(rows)]


@router.delete("/chat/history", status_code=204)
def new_chat(user: CurrentUser, db: Db) -> None:
    db.execute(delete(ChatMessage).where(ChatMessage.user_id == user.id))
    db.execute(delete(ChatState).where(ChatState.user_id == user.id))
    db.commit()


@router.get("/suggestions")
def suggestions(user: CurrentUser, db: Db) -> SuggestionsOut:
    """Opening prompts chosen from the time of day, the user's diet and past orders."""
    meal, cuisine = meal_suggestion(user.profile.city)
    usual = Commerce(db, user).usual()
    prompts = [f"My usual {usual['name']} from {usual['restaurant']}"] if usual else []
    prompts.append(f"{cuisine} for {meal} under ₹300")
    if user.profile.diet in ("veg", "jain"):
        prompts += [
            "Something spicy with paneer" if user.profile.diet == "veg" else "A light Jain meal",
            "Kuch meetha khilao under ₹200",
        ]
    else:
        prompts += ["Something spicy that arrives in 40 minutes", "Chicken roll for two"]
    return SuggestionsOut(meal=meal, prompts=prompts[:4])
