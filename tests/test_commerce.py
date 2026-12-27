import math
from datetime import timedelta

import pytest

from app import simulator
from app.db import SessionLocal, utcnow
from app.geo import CITY_CENTRES, distance_km
from app.models import Confirmation, Order


def code(response) -> str:
    return response.json()["error"]["code"]


def results(user, **params) -> tuple[dict, list[dict]]:
    data = user.http.get("/api/restaurants", params=params).json()
    return data, [d for r in data["restaurants"] for d in r["dishes"]]


def test_search_filters(new_user):
    user = new_user()
    data, dishes = results(user, cuisine="North Indian", veg=True, max_price=300, min_rating=4, max_eta=45, limit=20)
    assert dishes and data["match"] == "exact"
    assert all(
        r["cuisine"] == "North Indian" and r["city"] == "Bengaluru" and r["is_open"] for r in data["restaurants"]
    )
    assert all(
        d["veg_type"] == "veg" and d["price"] <= 300 and d["rating"] >= 4 and d["eta_minutes"] <= 45 for d in dishes
    )


def test_eta_is_prep_plus_travel(new_user, dataset):
    menu = new_user().http.get("/api/restaurants/R001/menu").json()
    r = dataset["restaurants"][0]
    travel = distance_km(r["lat"], r["lng"], *CITY_CENTRES["Bengaluru"]) / 25 * 60
    raw = {d["id"]: d for d in dataset["dishes"]}
    assert len(menu["dishes"]) == 25
    assert all(d["eta_minutes"] == math.ceil(raw[d["id"]]["prep_minutes"] + travel) for d in menu["dishes"])


def test_search_explains_hidden_and_missing_dishes(new_user):
    data, dishes = results(new_user(allergens=["shellfish"], city="Chennai"), q="prawn curry")
    assert data["match"] != "exact" and any("shellfish" in n for n in data["notices"])
    assert all("shellfish" not in d["allergens"] for d in dishes)
    data, _ = results(new_user(diet="veg", city="Pune"), q="paneer biryani")
    assert data["match"] == "partial" and any("No open restaurant" in n for n in data["notices"])
    data, _ = results(new_user(), q="Spice House 7")
    assert any("no restaurant called Spice House 7" in n for n in data["notices"])


def test_search_corrects_spelling(new_user):
    data, dishes = results(new_user(city="Hyderabad"), q="chiken biriyani")
    assert data["match"] == "exact" and all("Chicken Biryani" in d["name"] for d in dishes)


def test_closed_restaurant_takes_no_orders(new_user, pick):
    dish = pick(is_open=False)
    assert code(new_user().add(dish["id"])) == "RESTAURANT_CLOSED"


def test_other_city_is_out_of_area(new_user):
    assert code(new_user(city="Pune").add("D0001")) == "OUT_OF_DELIVERY_AREA"


@pytest.mark.parametrize(
    ("profile", "wanted", "expected"),
    [
        ({"allergens": ["peanut"]}, lambda d: "peanut" in d["allergens"], "ALLERGEN_BLOCKED"),
        ({"allergens": ["nuts"]}, lambda d: "tree_nut" in d["allergens"], "ALLERGEN_BLOCKED"),
        ({"allergens": ["fish"]}, lambda d: d["name"].startswith("Fish Fry"), "ALLERGEN_BLOCKED"),
        ({"diet": "veg"}, lambda d: d["veg_type"] == "nonveg", "DIET_BLOCKED"),
        ({"diet": "veg"}, lambda d: d["veg_type"] == "egg", "DIET_BLOCKED"),
        ({"diet": "eggetarian"}, lambda d: d["veg_type"] == "nonveg", "DIET_BLOCKED"),
        ({"diet": "jain"}, lambda d: d["veg_type"] == "veg" and not d["jain_friendly"], "DIET_BLOCKED"),
    ],
)
def test_unsafe_dishes_are_refused(new_user, pick, dataset, profile, wanted, expected):
    open_ids = {r["id"]: r["city"] for r in dataset["restaurants"] if r["is_open"]}
    dish = next(d for d in dataset["dishes"] if d["restaurant_id"] in open_ids and wanted(d))
    user = new_user(city=open_ids[dish["restaurant_id"]], **profile)
    assert code(user.add(dish["id"])) == expected
    assert user.cart()["items"] == []


def test_profile_change_blocks_a_dish_already_in_the_cart(new_user, pick):
    dish = pick(dairy=lambda d: "dairy" in d["allergens"])
    user = new_user()
    user.add(dish["id"])
    confirmation = user.preview()["confirmation_id"]
    user.http.put("/api/profile", json={"diet": "nonveg", "allergens": ["dairy"], "city": "Bengaluru"})
    assert user.cart()["notices"]
    assert code(user.http.post("/api/orders/preview")) == "ALLERGEN_BLOCKED"
    assert code(user.place(confirmation)) == "ALLERGEN_BLOCKED"


def test_cart_quantities_and_single_restaurant(new_user, dataset):
    user = new_user()
    user.add("D0001", 2)
    assert user.add("D0001").json()["items"][0]["quantity"] == 3
    assert user.add("D0001", 2, mode="set").json()["items"][0]["quantity"] == 2
    other = next(d for d in dataset["dishes"] if d["restaurant_id"] == "R007")
    assert code(user.add(other["id"])) == "DIFFERENT_RESTAURANT"
    assert user.add(other["id"], replace_cart=True).json()["restaurant_id"] == "R007"
    empty = user.add(other["id"], 0, mode="set").json()
    assert empty["items"] == [] and empty["restaurant_id"] is None


def test_confirmation_rules(new_user):
    user = new_user()
    assert code(user.place("made-up")) == "CONFIRMATION_INVALID"
    assert code(user.http.post("/api/orders/preview")) == "EMPTY_CART"
    user.add("D0001")
    stale = user.preview()["confirmation_id"]
    user.add("D0001")
    assert code(user.place(stale)) == "CART_CHANGED"
    superseded, fresh = user.preview()["confirmation_id"], user.preview()["confirmation_id"]
    assert code(user.place(superseded)) == "CONFIRMATION_EXPIRED"
    order = user.place(fresh)
    assert order.status_code == 201 and order.json()["status"] == "PLACED"
    assert code(user.place(fresh)) == "CONFIRMATION_USED"
    assert user.cart()["items"] == [] and len(user.orders()) == 1


def test_expired_confirmation(new_user):
    user = new_user()
    user.add("D0001")
    confirmation = user.preview()["confirmation_id"]
    with SessionLocal() as db:
        db.get(Confirmation, confirmation).expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert code(user.place(confirmation)) == "CONFIRMATION_EXPIRED"
    assert user.orders() == []


@pytest.mark.parametrize(("budget", "quantity"), [(None, 10), (400, 2)])
def test_large_or_over_budget_orders_need_a_second_yes(new_user, budget, quantity):
    user = new_user(budget=budget)
    user.add("D0001", quantity)
    preview = user.preview()
    assert preview["needs_second_confirmation"]
    first = user.place(preview["confirmation_id"])
    assert code(first) == "SECOND_CONFIRMATION_REQUIRED" and user.orders() == []
    assert code(user.place(preview["confirmation_id"])) == "CONFIRMATION_USED"
    assert user.place(first.json()["error"]["details"]["confirmation_id"]).status_code == 201


def _age(order_id: str, seconds: int) -> None:
    with SessionLocal() as db:
        db.get(Order, order_id).placed_at = utcnow() - timedelta(seconds=seconds)
        db.commit()


def test_order_lifecycle(new_user):
    user = new_user()
    user.add("D0001")
    order_id = user.place(user.preview()["confirmation_id"]).json()["order_id"]
    for seconds, status in (
        (0, "PLACED"),
        (30, "ACCEPTED"),
        (90, "PREPARING"),
        (200, "OUT_FOR_DELIVERY"),
        (400, "DELIVERED"),
    ):
        _age(order_id, seconds)
        assert user.http.get(f"/api/orders/{order_id}").json()["status"] == status
    assert code(user.http.post(f"/api/orders/{order_id}/cancel")) == "CANNOT_CANCEL"


def test_cancel_stops_the_lifecycle(new_user):
    user = new_user()
    user.add("D0001")
    order_id = user.place(user.preview()["confirmation_id"]).json()["order_id"]
    assert user.http.post(f"/api/orders/{order_id}/cancel").json()["status"] == "CANCELLED"
    placed = utcnow() - timedelta(hours=1)
    history = simulator.timeline(placed, placed + timedelta(seconds=30))
    assert [s for s, _ in history] == ["PLACED", "ACCEPTED", "CANCELLED"]
