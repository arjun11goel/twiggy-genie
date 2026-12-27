"""Commerce rules. REST routes, MCP tools and Genie all go through this class."""

import hashlib
import json
import math
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import guardrails, simulator
from .catalog import DishInfo, RestaurantInfo, get_catalog
from .config import get_settings
from .db import as_utc, utcnow
from .errors import CommerceError
from .geo import distance_km, travel_minutes
from .guardrails import DietaryRules
from .models import Cart, CartItem, Confirmation, Order, OrderItem, User
from .schemas import (
    CartLine,
    CartOut,
    DishOut,
    MenuDishOut,
    MenuResult,
    OrderLine,
    OrderOut,
    PreviewOut,
    RestaurantMatch,
    RestaurantOut,
    SearchFilters,
    SearchResult,
    StatusEvent,
)

MAX_QUANTITY = 50
SORT_KEYS = {
    "relevance": lambda d, eta: (-d.rating, eta, d.price),
    "price": lambda d, eta: (d.price, -d.rating),
    "rating": lambda d, eta: (-d.rating, d.price),
    "eta": lambda d, eta: (eta, -d.rating),
}


class Commerce:
    def __init__(self, db: Session, user: User):
        self.db = db
        self.user = user
        self.profile = user.profile
        self.catalog = get_catalog()
        self.settings = get_settings()
        self.rules = DietaryRules(self.profile.diet, frozenset(self.profile.allergens))

    # Delivery time

    def _distance(self, restaurant: RestaurantInfo) -> float:
        return distance_km(restaurant.lat, restaurant.lng, self.profile.lat, self.profile.lng)

    def _eta(self, restaurant: RestaurantInfo, prep_minutes: int) -> int:
        travel = travel_minutes(self._distance(restaurant), self.settings.travel_speed_kmph)
        return math.ceil(prep_minutes + travel)

    # Views

    def _restaurant_out(self, r: RestaurantInfo) -> RestaurantOut:
        km = self._distance(r)
        return RestaurantOut(
            id=r.id,
            name=r.name,
            city=r.city,
            cuisine=r.cuisine,
            description=r.description,
            rating=r.rating,
            is_open=r.is_open,
            open_hours=r.open_hours,
            price_band=r.price_band,
            distance_km=round(km, 1),
            travel_minutes=math.ceil(travel_minutes(km, self.settings.travel_speed_kmph)),
        )

    def _dish_out(self, d: DishInfo) -> DishOut:
        r = self.catalog.restaurants[d.restaurant_id]
        return DishOut(
            id=d.id,
            name=d.name,
            price=d.price,
            veg_type=d.veg_type,
            jain_friendly=d.jain_friendly,
            spice_level=d.spice_level,
            allergens=sorted(d.allergens),
            rating=d.rating,
            prep_minutes=d.prep_minutes,
            eta_minutes=self._eta(r, d.prep_minutes),
        )

    def _allergen_notices(self, rules: DietaryRules | None = None) -> list[str]:
        return [
            f"The catalogue has no data on {a.replace('_', ' ')}. Ask the restaurant before ordering."
            for a in (rules or self.rules).untracked_allergens
        ]

    # Search and menu

    def search(
        self,
        query: str = "",
        cuisine: str = "",
        veg_only: bool = False,
        jain_only: bool = False,
        exclude_allergens: list[str] | None = None,
        max_price: int | None = None,
        min_rating: float | None = None,
        max_eta_minutes: int | None = None,
        min_spice: int | None = None,
        max_spice: int | None = None,
        sort_by: str = "relevance",
        limit: int = 5,
    ) -> SearchResult:
        city = self.profile.city
        allergens = self.rules.allergens | set(guardrails.normalise_allergens(exclude_allergens or []))
        rules = DietaryRules(self._stricter_diet(veg_only, jain_only), frozenset(allergens))
        notices = self._allergen_notices(rules)
        if max_price is None and self.profile.budget:
            max_price = self.profile.budget
            notices.append(f"Showing dishes within the default budget of Rs {max_price}.")

        # A restaurant asked for by name limits the search to that restaurant.
        named = self.catalog.find_restaurant(city, query) if query else None
        if named:
            query = " ".join(w for w in query.lower().split() if w not in named.name.lower().split())
            if not named.is_open:
                notices.append(f"{named.name} is closed and cannot take orders.")
        elif query and (wanted := self.catalog.named_restaurant(query)):
            notices.append(f"There is no restaurant called {wanted} in {city}.")

        pool = [
            d for r in ([named] if named else self.catalog.by_city[city]) if r.is_open for d in self.catalog.menus[r.id]
        ]
        terms = self.catalog.query_terms(query)
        if cuisine:
            wanted_cuisine = next((c for c in self.catalog.cuisines if c.lower() == cuisine.strip().lower()), None)
            if wanted_cuisine:
                in_cuisine = [d for d in pool if self.catalog.restaurants[d.restaurant_id].cuisine == wanted_cuisine]
            else:
                in_cuisine = []
                terms += [t for t in self.catalog.query_terms(cuisine) if t not in terms]
        else:
            wanted_cuisine, in_cuisine = None, pool

        def fits(d: DishInfo) -> bool:
            return (
                not guardrails.violations(rules, d)
                and (max_price is None or d.price <= max_price)
                and (min_rating is None or d.rating >= min_rating)
                and (min_spice is None or d.spice_level >= min_spice)
                and (max_spice is None or d.spice_level <= max_spice)
                and (
                    max_eta_minutes is None
                    or self._eta(self.catalog.restaurants[d.restaurant_id], d.prep_minutes) <= max_eta_minutes
                )
            )

        candidates = in_cuisine if wanted_cuisine or not cuisine else pool
        full = [d for d in candidates if self.catalog.match_score(d, terms) == len(terms)]
        found = [d for d in full if fits(d)]
        match = "exact"
        if not found:
            asked_for = " ".join(filter(None, [query.strip(), cuisine.strip()])) or "that"
            blocked = sorted({reason for d in full for reason in guardrails.violations(rules, d)})
            if blocked:
                notices.append(f"Dishes matching '{asked_for}' exist but were hidden: {'; '.join(blocked)}.")
            elif full:
                notices.append(
                    f"'{asked_for}' is available in {city}, but not within the price, time, rating or spice limits."
                )
            else:
                notices.append(f"No open restaurant in {city} serves '{asked_for}'.")
            # Relax what was asked for, never the diet, allergens, price or time.
            safe = [d for d in pool if fits(d)]
            best = max((self.catalog.match_score(d, terms) for d in safe), default=0)
            if best:
                found, match = [d for d in safe if self.catalog.match_score(d, terms) == best], "partial"
            else:
                found, match = safe, "alternatives" if safe else "none"
        return self._search_result(
            found,
            match,
            sort_by,
            limit,
            notices,
            SearchFilters(
                city=city,
                diet=rules.diet,
                excluded_allergens=sorted(allergens),
                max_price=max_price,
                max_eta_minutes=max_eta_minutes,
                min_rating=min_rating,
                min_spice=min_spice,
                max_spice=max_spice,
            ),
        )

    def _stricter_diet(self, veg_only: bool, jain_only: bool) -> str:
        """Search flags can tighten the profile's diet but never loosen it."""
        if jain_only or self.profile.diet == "jain":
            return "jain"
        return "veg" if veg_only else self.profile.diet

    def _search_result(self, found, match, sort_by, limit, notices, filters) -> SearchResult:
        key = SORT_KEYS.get(sort_by, SORT_KEYS["relevance"])
        out = {d.id: self._dish_out(d) for d in found}
        grouped: dict[str, list[DishOut]] = {}
        for d in sorted(found, key=lambda d: key(d, out[d.id].eta_minutes)):
            grouped.setdefault(d.restaurant_id, []).append(out[d.id])
        restaurants = [
            RestaurantMatch(**self._restaurant_out(self.catalog.restaurants[rid]).model_dump(), dishes=dishes[:4])
            for rid, dishes in list(grouped.items())[: max(1, min(limit, 20))]
        ]
        return SearchResult(
            match=match, restaurants=restaurants, total_dishes=len(found), applied_filters=filters, notices=notices
        )

    def menu(self, restaurant_id: str) -> MenuResult:
        restaurant = self.catalog.restaurants.get(restaurant_id.strip().upper())
        if not restaurant:
            raise CommerceError("RESTAURANT_NOT_FOUND", f"No restaurant with id {restaurant_id}", 404)
        notices = self._allergen_notices()
        if not restaurant.is_open:
            notices.append(f"{restaurant.name} is closed and cannot take orders.")
        if restaurant.city != self.profile.city:
            notices.append(f"{restaurant.name} is in {restaurant.city} and does not deliver to {self.profile.city}.")
        dishes = []
        for d in self.catalog.menus[restaurant.id]:
            reasons = self._unorderable_reasons(d)
            dishes.append(MenuDishOut(**self._dish_out(d).model_dump(), orderable=not reasons, blocked_reasons=reasons))
        return MenuResult(restaurant=self._restaurant_out(restaurant), dishes=dishes, notices=notices)

    def _unorderable_reasons(self, d: DishInfo) -> list[str]:
        r = self.catalog.restaurants[d.restaurant_id]
        reasons = guardrails.violations(self.rules, d)
        if not r.is_open:
            reasons.append("restaurant is closed")
        if r.city != self.profile.city:
            reasons.append(f"restaurant does not deliver to {self.profile.city}")
        return reasons

    # Cart

    def _get_cart(self, lock: bool = False) -> Cart:
        statement = select(Cart).where(Cart.user_id == self.user.id).execution_options(populate_existing=True)
        cart = self.db.scalar(statement.with_for_update() if lock else statement)
        if cart is None:
            cart = Cart(user_id=self.user.id, items=[])
            self.db.add(cart)
            self.db.flush()
        return cart

    def _check_dish(self, d: DishInfo) -> None:
        r = self.catalog.restaurants[d.restaurant_id]
        if not r.is_open:
            raise CommerceError("RESTAURANT_CLOSED", f"{r.name} is closed and cannot take orders.")
        if r.city != self.profile.city:
            raise CommerceError(
                "OUT_OF_DELIVERY_AREA", f"{r.name} is in {r.city} and does not deliver to {self.profile.city}."
            )
        if reasons := guardrails.violations(self.rules, d):
            code = "ALLERGEN_BLOCKED" if any("allergen" in x for x in reasons) else "DIET_BLOCKED"
            raise CommerceError(code, f"{d.name} cannot be ordered: {'; '.join(reasons)}.", dish_id=d.id)

    def add_to_cart(self, dish_id: str, quantity: int = 1, mode: str = "add", replace_cart: bool = False) -> CartOut:
        dish = self.catalog.dishes.get(dish_id.strip().upper())
        if not dish:
            raise CommerceError("DISH_NOT_FOUND", f"No dish with id {dish_id}", 404)
        if quantity < (0 if mode == "set" else 1):
            raise CommerceError(
                "INVALID_QUANTITY", "Quantity must be at least 1. Use mode 'set' with 0 to remove.", 422
            )

        cart = self._get_cart(lock=True)
        line = next((i for i in cart.items if i.dish_id == dish.id), None)
        if mode == "set" and quantity == 0:
            if line:
                cart.items.remove(line)
        else:
            self._check_dish(dish)
            if cart.items and cart.restaurant_id != dish.restaurant_id:
                if not replace_cart:
                    current = self.catalog.restaurants[cart.restaurant_id].name
                    raise CommerceError(
                        "DIFFERENT_RESTAURANT",
                        f"The cart has dishes from {current}, and an order can only come from one restaurant. "
                        "Ask the user, then retry with replace_cart=true to start a new cart.",
                    )
                cart.items.clear()
                self.db.flush()
                line = None
            wanted = quantity if mode == "set" else quantity + (line.quantity if line else 0)
            if wanted > MAX_QUANTITY:
                raise CommerceError("INVALID_QUANTITY", f"At most {MAX_QUANTITY} of one dish per order.", 422)
            if line:
                line.quantity = wanted
            else:
                cart.items.append(CartItem(user_id=self.user.id, dish_id=dish.id, quantity=wanted))
            cart.restaurant_id = dish.restaurant_id
        if not cart.items:
            cart.restaurant_id = None
        cart.updated_at = utcnow()
        self.db.commit()
        return self._cart_out(cart)

    def view_cart(self) -> CartOut:
        cart = self._get_cart()
        self.db.commit()
        return self._cart_out(cart)

    def _cart_out(self, cart: Cart) -> CartOut:
        dishes = [(self.catalog.dishes[i.dish_id], i.quantity) for i in cart.items]
        restaurant = self.catalog.restaurants[cart.restaurant_id] if cart.restaurant_id else None
        total = sum(d.price * q for d, q in dishes)
        budget = self.profile.budget
        notices = self._allergen_notices() if dishes else []
        # A profile edit can make a dish that is already in the cart unsafe.
        for d, _ in dishes:
            if reasons := self._unorderable_reasons(d):
                notices.append(f"{d.name} can no longer be ordered: {'; '.join(reasons)}.")
        return CartOut(
            restaurant_id=restaurant.id if restaurant else None,
            restaurant_name=restaurant.name if restaurant else None,
            items=[
                CartLine(
                    dish_id=d.id,
                    name=d.name,
                    veg_type=d.veg_type,
                    spice_level=d.spice_level,
                    quantity=q,
                    unit_price=d.price,
                    line_total=d.price * q,
                )
                for d, q in dishes
            ],
            item_count=sum(q for _, q in dishes),
            total=total,
            eta_minutes=self._eta(restaurant, max(d.prep_minutes for d, _ in dishes))
            if restaurant and dishes
            else None,
            budget=budget,
            over_budget=budget is not None and total > budget,
            notices=notices,
        )

    # Preview and placement

    def _fingerprint(self, cart: Cart) -> str:
        """Hash of everything the user agreed to. Any change makes an earlier confirmation useless."""
        content = {
            "restaurant": cart.restaurant_id,
            "items": sorted((i.dish_id, i.quantity, self.catalog.dishes[i.dish_id].price) for i in cart.items),
            "address": [self.profile.address, self.profile.city, self.profile.lat, self.profile.lng],
            "rules": [self.profile.diet, sorted(self.profile.allergens)],
            "budget": self.profile.budget,
        }
        return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()

    def _second_confirmation_reasons(self, total: int) -> list[str]:
        reasons = []
        if self.profile.budget is not None and total > self.profile.budget:
            reasons.append(f"above the budget of Rs {self.profile.budget}")
        if total > self.settings.high_value_limit:
            reasons.append(f"above the Rs {self.settings.high_value_limit} limit")
        return reasons

    def _orderable_cart(self, lock: bool = False) -> tuple[Cart, CartOut]:
        cart = self._get_cart(lock)
        if not cart.items:
            raise CommerceError("EMPTY_CART", "The cart is empty. Add a dish first.")
        for item in cart.items:
            self._check_dish(self.catalog.dishes[item.dish_id])
        return cart, self._cart_out(cart)

    def _issue_confirmation(self, cart: Cart, total: int, stage: int) -> Confirmation:
        now = utcnow()
        self.db.execute(
            update(Confirmation)
            .where(Confirmation.user_id == self.user.id, Confirmation.used_at.is_(None), Confirmation.expires_at > now)
            .values(expires_at=now)
        )
        confirmation = Confirmation(
            user_id=self.user.id,
            cart_fingerprint=self._fingerprint(cart),
            stage=stage,
            total=total,
            expires_at=now + timedelta(minutes=self.settings.confirmation_ttl_minutes),
        )
        self.db.add(confirmation)
        self.db.flush()
        return confirmation

    def preview_order(self) -> PreviewOut:
        cart, view = self._orderable_cart(lock=True)
        confirmation = self._issue_confirmation(cart, view.total, stage=1)
        self.db.commit()
        reasons = self._second_confirmation_reasons(view.total)
        message = "Show this summary to the user and call place_order only after they agree."
        if reasons:
            message += f" This order needs to be confirmed twice because Rs {view.total} is {' and '.join(reasons)}."
        return PreviewOut(
            confirmation_id=confirmation.id,
            expires_at=as_utc(confirmation.expires_at),
            cart=view,
            delivery_address=self.profile.address,
            needs_second_confirmation=bool(reasons),
            confirmation_reasons=reasons,
            message=message,
        )

    def place_order(self, confirmation_id: str) -> OrderOut:
        # The cart lock serialises concurrent attempts by the same user on Postgres.
        cart = self._get_cart(lock=True)
        confirmation = self.db.get(Confirmation, confirmation_id.strip())
        if confirmation is None or confirmation.user_id != self.user.id:
            raise CommerceError(
                "CONFIRMATION_INVALID", "This confirmation id is not valid. Call preview_order to get one.", 403
            )
        if confirmation.used_at:
            raise CommerceError("CONFIRMATION_USED", "This confirmation id has already been used.")
        if as_utc(confirmation.expires_at) <= utcnow():
            raise CommerceError("CONFIRMATION_EXPIRED", "This confirmation has expired. Preview the order again.")
        cart, view = self._orderable_cart()
        if confirmation.cart_fingerprint != self._fingerprint(cart):
            raise CommerceError(
                "CART_CHANGED", "The cart or profile changed after the preview. Preview the order again."
            )

        # The conditional update is what makes an id single-use, even if two requests race.
        claimed = self.db.execute(
            update(Confirmation)
            .where(Confirmation.id == confirmation.id, Confirmation.used_at.is_(None))
            .values(used_at=utcnow())
        )
        if claimed.rowcount != 1:
            self.db.rollback()
            raise CommerceError("CONFIRMATION_USED", "This confirmation id has already been used.")

        reasons = self._second_confirmation_reasons(view.total)
        if reasons and confirmation.stage == 1:
            second = self._issue_confirmation(cart, view.total, stage=2)
            self.db.commit()
            raise CommerceError(
                "SECOND_CONFIRMATION_REQUIRED",
                f"The order has not been placed: Rs {view.total} is {' and '.join(reasons)}. Ask the user again. If they still agree, "
                "call place_order with the new confirmation id.",
                confirmation_id=second.id,
                expires_at=as_utc(second.expires_at).isoformat(),
                total=view.total,
                reasons=reasons,
            )

        order = Order(
            user_id=self.user.id,
            restaurant_id=cart.restaurant_id,
            confirmation_id=confirmation.id,
            total=view.total,
            eta_minutes=view.eta_minutes,
            delivery_address=self.profile.address,
            items=[
                OrderItem(dish_id=i.dish_id, name=i.name, unit_price=i.unit_price, quantity=i.quantity)
                for i in view.items
            ],
        )
        self.db.add(order)
        cart.items.clear()
        cart.restaurant_id = None
        self.db.commit()
        return self._order_out(order)

    # Orders

    def _get_order(self, order_id: str | None) -> Order:
        statement = select(Order).where(Order.user_id == self.user.id)
        if order_id:
            statement = statement.where(Order.id == order_id.strip())
        order = self.db.scalar(statement.order_by(Order.placed_at.desc()).limit(1))
        if not order:
            raise CommerceError("ORDER_NOT_FOUND", "No such order on this account.", 404)
        return order

    def _order_out(self, order: Order) -> OrderOut:
        history = simulator.timeline(order.placed_at, order.cancelled_at)
        status = history[-1][0]
        return OrderOut(
            order_id=order.id,
            status=status,
            restaurant_id=order.restaurant_id,
            restaurant_name=self.catalog.restaurants[order.restaurant_id].name,
            items=[
                OrderLine(dish_id=i.dish_id, name=i.name, unit_price=i.unit_price, quantity=i.quantity)
                for i in order.items
            ],
            total=order.total,
            eta_minutes=order.eta_minutes,
            delivery_address=order.delivery_address,
            placed_at=as_utc(order.placed_at),
            history=[StatusEvent(status=s, at=at) for s, at in history],
            can_cancel=status in simulator.CANCELLABLE,
        )

    def track_order(self, order_id: str | None = None) -> OrderOut:
        return self._order_out(self._get_order(order_id))

    def list_orders(self, limit: int = 20) -> list[OrderOut]:
        rows = self.db.scalars(
            select(Order).where(Order.user_id == self.user.id).order_by(Order.placed_at.desc()).limit(limit)
        )
        return [self._order_out(o) for o in rows]

    def cancel_order(self, order_id: str) -> OrderOut:
        order = self._get_order(order_id)
        status = simulator.current_status(order.placed_at, order.cancelled_at)
        if status not in simulator.CANCELLABLE:
            raise CommerceError(
                "CANNOT_CANCEL",
                f"The order is {status} and can no longer be cancelled.",
                status=409,
                order_status=status,
            )
        order.cancelled_at = utcnow()
        self.db.commit()
        return self._order_out(order)

    # Preference memory

    def usual(self) -> dict | None:
        """The most frequently ordered dish that this user can still order. Recent dishes win ties."""
        counts: dict[str, int] = {}
        orders = self.db.scalars(
            select(Order)
            .where(Order.user_id == self.user.id, Order.cancelled_at.is_(None))
            .order_by(Order.placed_at.desc())
            .limit(30)
        ).all()
        for order in orders:
            for item in order.items:
                counts[item.dish_id] = counts.get(item.dish_id, 0) + 1
        for dish_id in sorted(counts, key=lambda k: -counts[k]):
            dish = self.catalog.dishes[dish_id]
            if not self._unorderable_reasons(dish):
                return {
                    "dish_id": dish.id,
                    "name": dish.name,
                    "price": dish.price,
                    "times_ordered": counts[dish_id],
                    "restaurant": self.catalog.restaurants[dish.restaurant_id].name,
                }
        return None
