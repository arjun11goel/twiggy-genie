"""Typed results shared by the REST API and the MCP tools."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
OrderStatus = Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]


class DishOut(BaseModel):
    id: str = Field(description="Dish id, for example D0001. Use this with add_to_cart.")
    name: str
    price: int = Field(description="Price in rupees")
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(description="0 (none) to 5 (very hot)")
    allergens: list[str]
    rating: float
    prep_minutes: int
    eta_minutes: int = Field(description="Preparation time plus travel time to the user's address")


class MenuDishOut(DishOut):
    orderable: bool = Field(description="False when this user must not be served the dish")
    blocked_reasons: list[str]


class RestaurantOut(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    rating: float
    is_open: bool
    open_hours: str
    price_band: int
    distance_km: float
    travel_minutes: int


class RestaurantMatch(RestaurantOut):
    dishes: list[DishOut] = Field(description="Best matching dishes that are safe for this user")


class SearchFilters(BaseModel):
    city: str
    diet: str
    excluded_allergens: list[str]
    max_price: int | None
    max_eta_minutes: int | None
    min_rating: float | None
    min_spice: int | None
    max_spice: int | None


class SearchResult(BaseModel):
    match: Literal["exact", "partial", "alternatives", "none"] = Field(
        description="exact: all search words matched. partial: some did. alternatives: nothing matched, "
        "other safe dishes are listed. none: nothing safe fits the filters."
    )
    restaurants: list[RestaurantMatch]
    total_dishes: int
    applied_filters: SearchFilters
    notices: list[str]


class MenuResult(BaseModel):
    restaurant: RestaurantOut
    dishes: list[MenuDishOut]
    notices: list[str]


class CartLine(BaseModel):
    dish_id: str
    name: str
    veg_type: str
    spice_level: int
    quantity: int
    unit_price: int
    line_total: int


class CartOut(BaseModel):
    restaurant_id: str | None
    restaurant_name: str | None
    items: list[CartLine]
    item_count: int
    total: int = Field(description="Cart total in rupees")
    eta_minutes: int | None
    budget: int | None
    over_budget: bool
    notices: list[str]


class PreviewOut(BaseModel):
    confirmation_id: str = Field(description="Pass this to place_order after the user agrees")
    expires_at: datetime
    cart: CartOut
    delivery_address: str
    needs_second_confirmation: bool = Field(
        description="True when the total is above the user's budget or Rs 2,000. The first place_order call "
        "will not place the order; it returns a second confirmation id to use after asking again."
    )
    confirmation_reasons: list[str]
    message: str


class StatusEvent(BaseModel):
    status: OrderStatus
    at: datetime


class OrderLine(BaseModel):
    dish_id: str
    name: str
    unit_price: int
    quantity: int


class OrderOut(BaseModel):
    order_id: str
    status: OrderStatus
    restaurant_id: str
    restaurant_name: str
    items: list[OrderLine]
    total: int
    eta_minutes: int
    delivery_address: str
    placed_at: datetime
    history: list[StatusEvent]
    can_cancel: bool
