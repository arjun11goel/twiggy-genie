import asyncio
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from ..commerce import Commerce
from ..db import SessionLocal
from ..models import User
from ..schemas import CartOut, MenuResult, OrderOut, PreviewOut, SearchResult
from ..security import CurrentUser, Db

router = APIRouter(prefix="/api")


def _commerce(user: CurrentUser, db: Db) -> Commerce:
    return Commerce(db, user)


Service = Annotated[Commerce, Depends(_commerce)]


@router.get("/restaurants")
def search(
    service: Service,
    q: str = "",
    cuisine: str = "",
    veg: bool = False,
    jain: bool = False,
    exclude_allergens: Annotated[list[str] | None, Query()] = None,
    max_price: Annotated[int | None, Query(ge=1)] = None,
    min_rating: Annotated[float | None, Query(ge=0, le=5)] = None,
    max_eta: Annotated[int | None, Query(ge=1)] = None,
    min_spice: Annotated[int | None, Query(ge=0, le=5)] = None,
    max_spice: Annotated[int | None, Query(ge=0, le=5)] = None,
    sort_by: Literal["relevance", "price", "rating", "eta"] = "relevance",
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
) -> SearchResult:
    return service.search(
        q, cuisine, veg, jain, exclude_allergens, max_price, min_rating, max_eta, min_spice, max_spice, sort_by, limit
    )


@router.get("/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str, service: Service) -> MenuResult:
    return service.menu(restaurant_id)


class CartItemIn(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=0, le=50)
    mode: Literal["add", "set"] = "add"
    replace_cart: bool = False


@router.get("/cart")
def view_cart(service: Service) -> CartOut:
    return service.view_cart()


@router.post("/cart/items")
def change_cart(item: CartItemIn, service: Service) -> CartOut:
    return service.add_to_cart(item.dish_id, item.quantity, item.mode, item.replace_cart)


@router.post("/orders/preview")
def preview(service: Service) -> PreviewOut:
    return service.preview_order()


class PlaceIn(BaseModel):
    confirmation_id: str


@router.post("/orders", status_code=201)
def place(data: PlaceIn, service: Service) -> OrderOut:
    return service.place_order(data.confirmation_id)


@router.get("/orders")
def list_orders(service: Service) -> list[OrderOut]:
    return service.list_orders()


@router.get("/orders/{order_id}")
def track(order_id: str, service: Service) -> OrderOut:
    return service.track_order(order_id)


@router.post("/orders/{order_id}/cancel")
def cancel(order_id: str, service: Service) -> OrderOut:
    return service.cancel_order(order_id)


@router.get("/orders/{order_id}/events")
async def order_events(order_id: str, request: Request, user: CurrentUser) -> StreamingResponse:
    """Server-sent events: one message per status change, until the order is delivered or cancelled."""
    user_id = user.id

    def read() -> OrderOut:
        with SessionLocal() as db:
            return Commerce(db, db.get(User, user_id)).track_order(order_id)

    first = await run_in_threadpool(read)

    async def stream():
        order, last_status = first, None
        while True:
            if order.status != last_status:
                last_status = order.status
                yield f"data: {json.dumps(order.model_dump(mode='json'))}\n\n"
            else:
                yield ": keep-alive\n\n"
            if order.status in ("DELIVERED", "CANCELLED") or await request.is_disconnected():
                return
            await asyncio.sleep(3)
            order = await run_in_threadpool(read)

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )
